"""Line coverage as every language's tools report it: ``{file: {line: hits}}``.

Languages bring their own way to run a suite under coverage; reading the
report and deciding what never ran is the same for all of them.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity

Coverage = dict[str, dict[int, int]]
# (name, first line, last line)
Span = tuple[str, int, int]

_CLASS = re.compile(r'<class\b[^>]*\bfilename="([^"]+)"')
_NUMBER = re.compile(r'\bnumber="(\d+)"')
_HITS = re.compile(r'\bhits="(\d+)"')


def parse_cobertura(xml: str) -> Coverage:
    """Cobertura XML (regex, no XML parser: the format is flat and this avoids
    an XML-parsing attack surface)."""
    cov: Coverage = {}
    current: dict[int, int] | None = None
    for m in re.finditer(r"<class\b[^>]*>|<line\b[^>]*>", xml):
        tag = m.group(0)
        cls = _CLASS.match(tag)
        if cls:
            current = cov.setdefault(cls.group(1).replace("\\", "/"), {})
            continue
        num, hits = _NUMBER.search(tag), _HITS.search(tag)  # any attribute order
        if num and hits and current is not None:
            n = int(num.group(1))
            current[n] = max(current.get(n, 0), int(hits.group(1)))
    return cov


def relative_to_root(file: str, root: Path, base: Path | None = None) -> str | None:
    """*file* as a POSIX path under *root*, or None when it is outside."""
    path = Path(file)
    if not path.is_absolute():
        path = (base or root) / path
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def parse_lcov(text: str, root: Path) -> Coverage:
    """An lcov tracefile; sources outside *root* (dependencies) are dropped."""
    cov: Coverage = {}
    current: dict[int, int] | None = None
    for line in text.splitlines():
        if line.startswith("SF:"):
            rel = relative_to_root(line[3:].strip(), root)
            current = cov.setdefault(rel, {}) if rel is not None else None
        elif line.startswith("DA:") and current is not None:
            number, _, rest = line[3:].partition(",")
            hits = rest.split(",")[0]
            if number.isdigit() and hits.lstrip("-").isdigit():
                current[int(number)] = current.get(int(number), 0) + int(hits)
    return cov


@dataclass
class Uncovered:
    """Changed code the suite did not prove."""

    functions: list[tuple[str, int, str]] = field(default_factory=list)
    lines: dict[str, list[int]] = field(default_factory=dict)
    # Files with code that the report does not mention at all.
    absent: list[str] = field(default_factory=list)
    # Functions the compiler emitted no lines for: never instantiated, or
    # compiled out on this platform. Neither run nor shown to be dead.
    unmeasured: list[tuple[str, int, str]] = field(default_factory=list)

    def failed(self) -> bool:
        return bool(self.functions or self.lines or self.absent)


def uncovered(
    root: Path,
    cov: Coverage,
    changed: dict[str, set[int] | None],
    function_spans: Callable[[bytes], list[Span]],
    *,
    absent_without_functions: bool = False,
) -> Uncovered:
    """What of *changed* (``None`` = the whole file) never ran under the suite.

    A file with no functions has nothing to execute, so its absence from the
    report means nothing unless *absent_without_functions* says otherwise.
    """
    out = Uncovered()
    for rel, lines in sorted(changed.items()):
        spans = [
            (name, first, last)
            for name, first, last in function_spans((root / rel).read_bytes())
            if lines is None or any(first <= n <= last for n in lines)
        ]
        hits = cov.get(rel)
        if not hits:
            if spans or absent_without_functions:
                out.absent.append(rel)
            continue
        for name, first, last in spans:
            counts = [hits[n] for n in range(first, last + 1) if n in hits]
            if not counts:
                out.unmeasured.append((rel, first, name))
            elif not any(counts):
                out.functions.append((rel, first, name))
        dead = sorted(n for n in (lines or ()) if hits.get(n) == 0)
        if dead:
            out.lines[rel] = dead
    return out


def coverage_audit(
    audit_id: str,
    label: str,
    command: str,
    root: Path,
    collected: tuple[Coverage | None, str],
    files: Iterable[str],
    function_spans: Callable[[bytes], list[Span]],
) -> AuditResult:
    """The audit module built on a coverage run: one MEDIUM per function in
    *files* that never executes, or an honest SKIP with the reason."""
    cov, why = collected
    if cov is None:
        return AuditResult(
            audit_id=audit_id,
            status=AuditStatus.SKIP,
            tool_missing="not installed" in why,
            stdout=f"SKIP: {why}",
        )
    never = uncovered(root, cov, dict.fromkeys(files), function_spans)
    findings = [
        Finding(
            rule_id=f"{audit_id.removesuffix('-coverage')}-never-run",
            severity=Severity.MEDIUM,
            message=f"{name} never executes under `{command}`",
            file=rel,
            line=line,
            language=audit_id.removesuffix("-coverage"),
            source=audit_id,
        )
        for rel, line, name in never.functions
    ]
    return AuditResult(
        audit_id=audit_id,
        status=AuditStatus.WARN if findings else AuditStatus.PASS,
        findings=findings,
        stdout=(
            f"{len(findings)} {label} function(s) never run under the suite"
            if findings
            else f"every instrumented {label} function runs ({len(cov)} files)"
        ),
    )
