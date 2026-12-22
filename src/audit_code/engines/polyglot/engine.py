"""The portable polyglot engine — language-agnostic wiring / phd / runtime audits.

Python gets the full ast-based audits (`wiring.py`, `phd.py`, `runtime.py`).
Every *other* language gets this portable, dependency-free subset:

  * wiring   — dead symbols: a definition whose name is never referenced
               anywhere else (the same token-appearance heuristic the Python
               wiring audit uses; conservative, so it under-reports rather than
               cries wolf).
  * phd      — correctness/security discipline: swallowed errors, catch-all
               handlers, dynamic code execution, hardcoded secrets, panics.
  * runtime  — hygiene: debug leftovers, debt markers, unbounded loops.

Each language declares a :class:`LangSpec` in ``adapters/<lang>/spec.py`` (file extensions, how a definition
looks, and which rules apply). Detection is by extension in a single tree walk,
so a language needs no full adapter to be scanned. Nothing is hardcoded to a
product domain, and an unsupported language returns an honest SKIP.
"""

import os
import re
from collections import Counter
from pathlib import Path

from audit_code.adapters._registry import LANGUAGES
from audit_code.core.audit_shared import SKIP_PARTS, configured_encoding
from audit_code.core.config import is_build_dir
from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity
from audit_code.engines.polyglot.shared_rules import SHARED_PHD, SHARED_RUNTIME
from audit_code.engines.extras import install_command
from audit_code.engines.polyglot.types import LangSpec, Rule

# Names that are entry points / framework callbacks — defining them without a
# local caller is normal, so they must never be flagged as dead.
_COMMON_ENTRY = frozenset(
    {
        "main",
        "Main",
        "init",
        "Init",
        "setup",
        "setUp",
        "teardown",
        "tearDown",
        "toString",
        "hashCode",
        "equals",
        "constructor",
        "new",
        "default",
        "run",
        "start",
        "stop",
        "handler",
        "Handler",
        "index",
    }
)


_IDENT = re.compile(r"[A-Za-z_]\w*")


# Specs come from the language registry; ``aliases`` select the same spec.
_ALL_SPECS: tuple[LangSpec, ...] = tuple(
    lang.spec for lang in LANGUAGES if lang.spec is not None
)
SPECS: dict[str, LangSpec] = {}
for _lang in LANGUAGES:
    if _lang.spec is not None:
        for _name in (_lang.name, *_lang.aliases):
            SPECS[_name] = _lang.spec


# AST checkers keyed by language, loaded through each language's
# ``load_ast_check`` hook. A missing tree-sitter grammar wheel is an
# environment limitation: recorded in _AST_SKIPS and surfaced as a SKIP note
# in the phd output. Any other import failure means the rule pack itself is
# broken and must raise — a blanket `except ImportError: pass` here once hid
# a wholesale deletion of the JS rules. Only ModuleNotFoundError is caught
# below, so a pack that imports but lost its `run` still fails loudly.
_AST_CHECKS: dict[str, object] = {}


_AST_SKIPS: dict[str, str] = {}


def _ast_skip_or_raise(exc: ModuleNotFoundError, *languages: str) -> None:
    """Record an expected missing-grammar skip; re-raise anything else."""
    if exc.name and exc.name.startswith("tree_sitter"):
        for lang in languages:
            _AST_SKIPS[lang] = f"{exc.name} not installed"
        return
    raise exc


for _lang in LANGUAGES:
    if _lang.load_ast is None:
        continue
    try:
        _check = _lang.load_ast()
    except ModuleNotFoundError as exc:
        _ast_skip_or_raise(exc, _lang.name, *_lang.aliases)
    else:
        for _name in (_lang.name, *_lang.aliases):
            _AST_CHECKS[_name] = _check


# Extension → canonical language, for single-walk detection.
_EXT_LANG: dict[str, str] = {}
for _spec in _ALL_SPECS:
    for _ext in _spec.extensions:
        _EXT_LANG[_ext] = _spec.language


def _project_excludes(root: Path) -> set[str]:
    """Extra skip names declared in the target's .audit-test-ignore."""
    extras: set[str] = set()
    ignore = root / ".audit-test-ignore"
    try:
        for line in ignore.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                extras.add(line)
    except OSError:
        pass
    return extras


def detect(root: Path) -> dict[str, list[Path]]:
    """One tree walk → ``{language: [files]}`` for every spec with files present."""
    root = Path(root)
    skip = SKIP_PARTS | _project_excludes(root)
    found: dict[str, list[Path]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames if d not in skip and not is_build_dir(here, d)
        ]
        for fn in filenames:
            lang = _EXT_LANG.get(os.path.splitext(fn)[1])
            if lang:
                found.setdefault(lang, []).append(Path(dirpath) / fn)
    return found


_DEAD_NAME = re.compile(r"^'([^']+)'")


def collect_dead_symbols(root: Path, languages: list[str] | None = None) -> list[dict]:
    """Dead symbols from the portable wiring scan, for every detected
    non-Python language (or only *languages*), as ``[{name, file, line, kind}]``
    — the same shape as ``wiring.collect_dead_symbols`` so ``deadcode`` can
    classify both together. ``kind`` carries the language."""
    root = Path(root)
    dead: list[dict] = []
    for lang, files in sorted(detect(root).items()):
        if languages and lang not in languages:
            continue
        for f in run("wiring", root, lang, files).findings:
            m = _DEAD_NAME.match(f.message)
            if f.rule_id == "poly-wiring-dead" and m:
                dead.append(
                    {"name": m.group(1), "file": f.file, "line": f.line, "kind": lang}
                )
    return dead


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _line_at(text: str, pos: int) -> str:
    """The full source line containing offset *pos*."""
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start : end if end != -1 else len(text)]


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _read(path: Path, encoding: str) -> str:
    try:
        return path.read_text(encoding=encoding, errors="replace")
    except OSError:
        return ""


def _is_inline_function_expr(text: str, start: int) -> bool:
    """True when a `(` immediately precedes the definition keyword — a named
    function EXPRESSION (IIFE or inline callback), as opposed to a statement.
    `(function foo() {...})()` invokes `foo` by the surrounding parens, not by
    name reference, so requiring a second occurrence of the name is wrong."""
    i = start - 1
    while i >= 0 and text[i] in " \t\n\r":
        i -= 1
    return i >= 0 and text[i] == "("


def _definitions(path: Path, text: str, spec: LangSpec) -> list[tuple[str, int]]:
    """``(name, line)`` of the definitions in *text* that are not public."""
    if spec.local_defs is not None:
        try:
            return spec.local_defs(path, text)
        except ModuleNotFoundError as exc:
            _ast_skip_or_raise(exc, spec.language)
    found: list[tuple[str, int]] = []
    for dp in spec.defs:
        for m in dp.regex.finditer(text):
            # Public/exported modifiers (export, pub) sit before the matched
            # definition, so test the whole source line, not just the match.
            if dp.public and dp.public.search(_line_at(text, m.start())):
                continue
            if _is_inline_function_expr(text, m.start()):
                continue
            found.append((m.group("name"), _line_of(text, m.start())))
    return found


def wiring_scan(root: Path, sources: dict[Path, str], spec: LangSpec) -> list[Finding]:
    """Flag definitions whose name is never referenced anywhere in the corpus."""
    if not spec.supports_wiring or not (spec.defs or spec.local_defs):
        return []
    # One tokenisation of the whole corpus → reference counts per identifier.
    refs: Counter = Counter()
    for text in sources.values():
        refs.update(_IDENT.findall(text))

    definitions: dict[str, list[tuple[Path, int]]] = {}
    for path, text in sources.items():
        if spec.exports_all is not None and spec.exports_all(path, sources, root):
            continue
        for name, line in _definitions(path, text, spec):
            if len(name) >= 3 and name not in _COMMON_ENTRY:
                definitions.setdefault(name, []).append((path, line))

    findings: list[Finding] = []
    for name, sites in definitions.items():
        # A reference count no greater than the number of definition sites means
        # the name appears only where it is defined — nothing uses it.
        if refs.get(name, 0) <= len(sites):
            for path, line in sites:
                findings.append(
                    Finding(
                        rule_id="poly-wiring-dead",
                        severity=Severity.MEDIUM,
                        message=f"{name!r} defined but never referenced",
                        file=_rel(path, root),
                        line=line,
                        language=spec.language,
                        source="polyglot",
                    )
                )
    return findings


def _apply_rules(
    root: Path, sources: dict[Path, str], rules: tuple[Rule, ...], lang: str
) -> list[Finding]:
    findings: list[Finding] = []
    for path, text in sources.items():
        for rule in rules:
            if rule.unless_file is not None and rule.unless_file.search(text):
                continue
            for m in rule.pattern.finditer(text):
                findings.append(
                    Finding(
                        rule_id=rule.rule_id,
                        severity=rule.severity,
                        message=rule.message,
                        file=_rel(path, root),
                        line=_line_of(text, m.start()),
                        language=lang,
                        source="polyglot",
                    )
                )
    return findings


def run(kind: str, root: Path, language: str, files: list[Path]) -> AuditResult:
    """Run one portable audit (``kind``) for ``language`` over ``files``.

    Returns an honest SKIP when the language has no spec, never a fake pass.
    """
    audit_id = f"{language}-{kind}"
    spec = SPECS.get(language)
    if spec is None:
        return AuditResult(
            audit_id=audit_id,
            status=AuditStatus.SKIP,
            stdout=f"SKIP: {kind} not supported for {language}",
        )
    root = Path(root)
    encoding = configured_encoding(root)
    sources = {f: _read(f, encoding) for f in files}
    # Language rules and wiring see comment-masked text; shared rules (debt
    # markers live in comments) see the raw source.
    masked = {f: spec.mask(t) for f, t in sources.items()} if spec.mask else sources
    if spec.mask_rules is not None and kind != "wiring":
        masked = {f: spec.mask_rules(_rel(f, root), t) for f, t in sources.items()}

    notes: tuple[str, ...] = ()
    if kind == "wiring":
        findings = wiring_scan(root, masked, spec)
        if spec.local_defs is not None and language in _AST_SKIPS:
            notes = (
                f"  SKIP: {language} definitions not parsed "
                f"({_AST_SKIPS[language]}); "
                + ("regex fallback ran" if spec.defs else "nothing was checked"),
            )
    elif kind == "phd":
        findings = _apply_rules(root, masked, spec.phd_rules, language)
        findings += _apply_rules(root, sources, SHARED_PHD, language)
        check = _AST_CHECKS.get(language)
        if check is not None:
            findings.extend(check(root, files))  # type: ignore[operator]
        elif language in _AST_SKIPS:
            notes = (
                f"  SKIP: {language} AST rules not run "
                f"({_AST_SKIPS[language]}); regex rules still ran",
            )
    elif kind == "runtime":
        findings = _apply_rules(root, masked, spec.runtime_rules, language)
        findings += _apply_rules(root, sources, SHARED_RUNTIME, language)
    else:
        return AuditResult(
            audit_id=audit_id,
            status=AuditStatus.SKIP,
            stdout=f"SKIP: unknown audit kind {kind!r}",
        )

    return _to_result(audit_id, kind, language, findings, len(files), notes)


def _to_result(
    audit_id: str,
    kind: str,
    language: str,
    findings: list[Finding],
    n_files: int,
    notes: tuple[str, ...] = (),
) -> AuditResult:
    high = sum(1 for f in findings if f.severity == Severity.HIGH)
    med = sum(1 for f in findings if f.severity == Severity.MEDIUM)
    status = (
        AuditStatus.FAIL
        if high
        else (AuditStatus.WARN if med or findings else AuditStatus.PASS)
    )
    lines = [
        f"{language} {kind}: scanned {n_files} file(s), {len(findings)} finding(s)"
    ]
    if notes and status == AuditStatus.PASS:
        # Only part of the rules ran, so finding nothing is not a clean bill.
        status = AuditStatus.SKIP
        lines.insert(0, f"SKIP: deep rules need {install_command([language])}")
    lines.extend(notes)
    for f in findings[:50]:
        loc = f"{f.file}:{f.line}" if f.file else ""
        lines.append(f"  [{f.severity.value}] {loc}  {f.message}")
    if len(findings) > 50:
        lines.append(f"  ... {len(findings) - 50} more")
    return AuditResult(
        audit_id=audit_id,
        status=status,
        findings=findings,
        completed=True,
        stdout="\n".join(lines),
    )
