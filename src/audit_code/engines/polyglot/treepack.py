"""Shared base for tree-sitter rule packs: one parse per file, rules keyed by
node type, plus the checks that read the same way in any language.

Language packs pass their own parser in, so this module never imports
tree-sitter and engines can load it without a grammar.
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from audit_code.adapters.base import rel
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import Finding, Severity

# A copied body shorter than this many tokens is a getter, not duplication.
_MIN_DUPLICATE_TOKENS = 40
GOD_FUNCTION_LINES = 120


def walk(node) -> Iterator:
    """*node* and its descendants in source order (no recursion limit)."""
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.children))


def ancestors(node) -> Iterator:
    cur = node.parent
    while cur is not None:
        yield cur
        cur = cur.parent


def node_text(node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def node_line(node) -> int:
    return node.start_point[0] + 1


def line_span(node) -> int:
    return node.end_point[0] - node.start_point[0] + 1


def has_code(block) -> bool:
    """Does a block hold anything but comments?"""
    return any(c.is_named and "comment" not in c.type for c in block.children)


def code_tokens(node, src: bytes) -> tuple[str, ...]:
    """The leaf tokens of *node*, comments and layout dropped."""
    return tuple(
        node_text(n, src)
        for n in walk(node)
        if not n.children and "comment" not in n.type
    )


def read_source(path: Path, encoding: str) -> bytes | None:
    try:
        return path.read_text(encoding=encoding, errors="replace").encode()
    except OSError:
        return None


@dataclass
class Unit:
    """One parsed file, as the rules see it."""

    path: Path
    rel: str
    src: bytes
    tree: object
    language: str
    findings: list[Finding]
    # Facts a language's prepare() step works out once per file.
    facts: dict = field(default_factory=dict)

    def text(self, node) -> str:
        return node_text(node, self.src)

    def report(self, rule_id: str, severity: Severity, message: str, node) -> None:
        self.findings.append(
            Finding(
                rule_id=rule_id,
                severity=severity,
                message=message,
                file=self.rel,
                line=node_line(node),
                language=self.language,
                source="ast-phd",
            )
        )


@dataclass(frozen=True)
class Pack:
    """A language's rules: ``node_rules`` maps a node type to its checks,
    ``project_rules`` see every unit at once. ``prepare(unit)`` fills facts."""

    language: str
    extensions: frozenset[str]
    parser: object
    node_rules: dict[str, tuple[Callable, ...]]
    project_rules: tuple[Callable, ...] = ()
    prepare: Callable[[Unit], None] | None = None

    def run(self, root: Path, files: list[Path]) -> list[Finding]:
        encoding = configured_encoding(root)
        findings: list[Finding] = []
        units: list[Unit] = []
        for path in files:
            if path.suffix not in self.extensions:
                continue
            src = read_source(path, encoding)
            if src is None:
                continue
            tree = self.parser.parse(src).root_node  # type: ignore[attr-defined]
            unit = Unit(path, rel(path, root), src, tree, self.language, findings)
            if self.prepare is not None:
                self.prepare(unit)
            for node in walk(tree):
                for rule in self.node_rules.get(node.type, ()):
                    rule(node, unit)
            units.append(unit)
        for project_rule in self.project_rules:
            project_rule(units)
        return findings


def report_duplicates(
    rule_id: str, functions: Iterable[tuple[Unit, object, str, object]]
) -> None:
    """Flag every copy after the first of an identical function body.

    *functions* yields ``(unit, node, name, body)``.
    """
    first: dict[tuple[str, ...], tuple[Unit, object, str]] = {}
    for unit, node, name, body in functions:
        tokens = code_tokens(body, unit.src)
        if len(tokens) < _MIN_DUPLICATE_TOKENS:
            continue
        seen = first.setdefault(tokens, (unit, node, name))
        if seen[1] is node:
            continue
        unit.report(
            rule_id,
            Severity.MEDIUM,
            f"{name}() has the same body as {seen[2]}() at "
            f"{seen[0].rel}:{node_line(seen[1])} — share one implementation",
            node,
        )


def report_lock_order(
    rule_id: str, unit: Unit, sequences: Iterable[tuple[object, str, list[str]]]
) -> None:
    """Flag a pair of locks one function takes as A→B and another as B→A.

    *sequences* yields ``(node, name, locks in the order they are taken)``.
    """
    taken: dict[tuple[str, str], str] = {}
    for node, name, locks in sequences:
        for i, held in enumerate(locks):
            for wanted in locks[i + 1 :]:
                if held == wanted:
                    continue
                other = taken.get((wanted, held))
                if other is not None:
                    unit.report(
                        rule_id,
                        Severity.MEDIUM,
                        f"{name}() locks {held} then {wanted}, but {other}() "
                        "takes them the other way round — potential deadlock",
                        node,
                    )
                    return
                taken.setdefault((held, wanted), name)


def parse_errors(
    files: Iterable[Path], parser, extensions: frozenset[str], encoding: str
) -> list[tuple[Path, int, str]]:
    """``(path, line, message)`` for each file the grammar cannot parse."""
    errors: list[tuple[Path, int, str]] = []
    for path in files:
        src = read_source(path, encoding) if path.suffix in extensions else None
        if src is None:
            continue
        tree = parser.parse(src).root_node
        if not tree.has_error:
            continue
        bad = next((n for n in walk(tree) if n.type == "ERROR" or n.is_missing), tree)
        what = f"missing {bad.type}" if bad.is_missing else "syntax error"
        errors.append((path, node_line(bad), what))
    return errors
