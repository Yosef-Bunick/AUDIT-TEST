"""G4 for compiled languages: put small bugs into the changed lines, and see
whether the tests notice.

Works on any tree-sitter grammar whose binary expressions carry an
``operator`` field. Each mutant is one text edit, compiled and tested on its
own, then undone. A mutant that does not compile proves nothing either way.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from audit_code.core.audit_config import MAX_MUTANTS
from audit_code.engines.polyglot.treepack import node_line, node_text, walk

_SWAPS = {
    "<": ">=", ">": "<=", "<=": ">", ">=": "<", "==": "!=", "!=": "==",
    "&&": "||", "||": "&&", "+": "-", "-": "+",
    "true": "false", "false": "true",
}  # fmt: skip
_BOOLEANS = frozenset({"boolean_literal", "true", "false"})
_INTEGERS = frozenset({"integer_literal", "number_literal"})
_SMALL_INT = re.compile(r"^([1-9]\d{0,2})([A-Za-z]\w*)?$")


@dataclass(frozen=True)
class Mutant:
    """Replace ``src[start:end]`` of *rel* with *new*."""

    rel: str
    line: int
    start: int
    end: int
    old: str
    new: str

    def __str__(self) -> str:
        return f"{self.rel}:{self.line} [{self.old} -> {self.new}]"


@dataclass(frozen=True)
class MutationResult:
    """``passed`` is None when no mutant could be judged."""

    passed: bool | None
    detail: str
    survivors: list[str]


def _edit(node, src: bytes) -> tuple[object, str] | None:
    """``(node to replace, new text)`` when *node* can hold a classic bug."""
    if node.type == "binary_expression":
        op = node.child_by_field_name("operator")
        new = _SWAPS.get(node_text(op, src)) if op is not None else None
        return (op, new) if new else None
    if node.type in _BOOLEANS and not node.children:
        return node, _SWAPS[node_text(node, src)]
    if node.type in _INTEGERS:
        m = _SMALL_INT.match(node_text(node, src))
        return (node, f"{int(m[1]) + 1}{m[2] or ''}") if m else None
    return None


def find_mutants(
    rel: str, src: bytes, bodies: list, lines: set[int] | None
) -> list[Mutant]:
    """Mutants inside the function *bodies*, on the changed *lines* only."""
    found: dict[int, Mutant] = {}
    for body in bodies:
        for node in walk(body):
            edit = _edit(node, src)
            if edit is None:
                continue
            target, new = edit
            line = node_line(target)
            if lines is None or line in lines:
                found[target.start_byte] = Mutant(  # type: ignore[attr-defined]
                    rel,
                    line,
                    target.start_byte,  # type: ignore[attr-defined]
                    target.end_byte,  # type: ignore[attr-defined]
                    node_text(target, src),
                    new,
                )
    return [found[k] for k in sorted(found)]


def sample(mutants: list[Mutant], cap: int = MAX_MUTANTS) -> list[Mutant]:
    """At most *cap* mutants, spread evenly instead of the first ones."""
    if len(mutants) <= cap:
        return mutants
    return [mutants[i * len(mutants) // cap] for i in range(cap)]


def run_mutants(
    shadow: Path,
    mutants: list[Mutant],
    compiles: Callable[[], bool],
    suite: Callable[[], int],
    kill_pct: int,
) -> MutationResult:
    """Judge each mutant: *suite* returning non-zero (or timing out) kills it."""
    killed = broken = 0
    survivors: list[str] = []
    for mutant in mutants:
        path = shadow / mutant.rel
        original = path.read_bytes()
        path.write_bytes(
            original[: mutant.start] + mutant.new.encode() + original[mutant.end :]
        )
        try:
            if not compiles():
                broken += 1
            elif suite() == 0:
                survivors.append(f"{mutant} mutant SURVIVED")
            else:
                killed += 1
        finally:
            path.write_bytes(original)
    judged = killed + len(survivors)
    if judged == 0:
        return MutationResult(
            None, f"none of the {broken} mutant(s) compiled", survivors
        )
    rate = 100.0 * killed / judged
    detail = f"{killed}/{judged} mutants killed ({rate:.0f}%)"
    if broken:
        detail += f", {broken} did not compile"
    return MutationResult(rate >= kill_pct, detail, survivors)
