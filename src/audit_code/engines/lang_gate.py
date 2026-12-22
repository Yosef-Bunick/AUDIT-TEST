"""The gate rungs that read the same for every non-Python language.

A language's ``gate.py`` supplies its parser, its suite and its coverage run;
these turn the answers into verdicts. Whatever cannot run is reported as NOT
proven, never counted as a pass.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

from audit_code.adapters._language import GateContext, Verdict
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.config import in_build_dir
from audit_code.engines.line_coverage import Uncovered
from audit_code.engines.mutation import (
    Mutant,
    MutationResult,
    find_mutants,
    run_mutants,
    sample,
)

_SEV_ORDER = {"HIGH": 3, "MEDIUM": 2, "INFO": 1}
_SHOWN = 5


def existing(root: Path, rels: list[str]) -> list[Path]:
    return [root / rel for rel in rels if (root / rel).exists()]


def syntax(
    changed: list[str],
    ctx: GateContext,
    label: str,
    parse_errors: Callable[[list[Path], str], list[tuple[Path, int, str]]],
) -> Verdict:
    """G0: every changed file must parse."""
    root = ctx.root
    paths = existing(root, changed)
    errors = [
        f"{p.relative_to(root).as_posix()}:{line} {msg}"
        for p, line, msg in parse_errors(paths, configured_encoding(root))
    ]
    if errors:
        return False, "; ".join(errors[:_SHOWN])
    return True, f"all {len(paths)} changed {label} file(s) parse"


def static_counts(tree: Path, language: str, severity: str | None) -> dict | None:
    """``{audit: count}`` of findings at/above *severity*; None = crashed."""
    from audit_code.engines.polyglot import engine as polyglot

    floor = _SEV_ORDER.get(severity or "INFO", 1)
    files = polyglot.detect(tree).get(language, [])
    counts = {}
    try:
        for kind in ("wiring", "phd", "runtime"):
            res = polyglot.run(kind, tree, language, files)
            counts[f"{language}-{kind}"] = sum(
                _SEV_ORDER.get(getattr(f.severity, "value", f.severity), 0) >= floor
                for f in res.findings
            )
    except Exception as exc:  # audit: ok (fail-closed: crash = gate failure)
        print(f"  {language} static audit crashed: {exc!r}")
        return None
    return counts


def static_regression(
    shadow: Path, language: str, label: str, args, severity: str | None, ctx
) -> Verdict:
    """G1: findings at HEAD vs with the changes; any increase fails."""
    if args.no_static:
        return True, "skipped (--no-static)"
    print(f"G1: {label} static audits at HEAD vs with-changes ...")
    head = shadow.parent / f"head_{language}"
    ctx.run(["git", "worktree", "add", "--detach", str(head), "HEAD"], ctx.root, 120)
    try:
        base = static_counts(head, language, severity) or {}
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(head)],
            cwd=str(ctx.root),
            capture_output=True,
            timeout=60,
        )
    now = static_counts(shadow, language, severity)
    if now is None:
        return False, f"{label} audit CRASHED — fail-closed"
    worse = {k: (base.get(k, 0), n) for k, n in now.items() if n > base.get(k, 0)}
    if not worse:
        return True, f"no new {severity or 'INFO'}+ {label} findings"
    return False, ", ".join(f"{k}: {b}->{n}" for k, (b, n) in worse.items())


def execution(label: str, command: str, missed: Uncovered) -> Verdict:
    """G3: every changed function and line must run under the suite."""
    if not missed.failed():
        return True, f"all changed {label} functions + lines execute under {command}"
    parts = []
    if missed.functions:
        parts.append(
            f"{len(missed.functions)} changed function(s) NEVER run: "
            + "; ".join(f"{r}:{ln} {n}" for r, ln, n in missed.functions[:_SHOWN])
        )
    parts += [
        f"{r}: {len(ls)} changed line(s) never run {ls[:4]}"
        for r, ls in missed.lines.items()
    ]
    parts += [f"{r}: absent from coverage (not instrumented?)" for r in missed.absent]
    return False, " | ".join(parts[:_SHOWN])


def unmeasured_note(missed: Uncovered) -> list[str]:
    """What G3 could not measure, for the NOT-proven list."""
    if not missed.unmeasured:
        return []
    names = ", ".join(f"{r}:{ln} {n}" for r, ln, n in missed.unmeasured[:_SHOWN])
    return [
        "G3 for code the compiler never emitted (unused generic or template, "
        f"or compiled out here): {names}"
    ]


def changed_mutants(
    shadow: Path,
    changed: dict[str, set[int] | None],
    functions: Callable[[bytes], list],
) -> list[Mutant]:
    """Mutants on the changed lines of the shipping functions *functions* finds."""
    found: list[Mutant] = []
    for rel, lines in changed.items():
        src = (shadow / rel).read_bytes()
        bodies = [fn.child_by_field_name("body") for fn in functions(src)]
        found += find_mutants(rel, src, bodies, lines)
    return found


def mutation(
    shadow: Path,
    mutants: list[Mutant],
    compiles: Callable[[], bool],
    suite: Callable[[], int],
    kill_pct: int,
) -> tuple[Verdict | None, list[str]]:
    """G4: ``(verdict, unproven)``; the verdict is None when nothing was judged."""
    if not mutants:
        return (True, "no mutation sites on changed lines"), []
    chosen = sample(mutants)
    print(f"G4: injecting {len(chosen)} mutant(s) into changed lines ...")
    result: MutationResult = run_mutants(shadow, chosen, compiles, suite, kill_pct)
    for survivor in result.survivors[:8]:
        print(f"    survivor: {survivor}")
    if result.passed is None:
        return None, [f"G4 mutation testing ({result.detail})"]
    return (result.passed, result.detail), []


def is_source(root: Path, rel: str, extensions: tuple[str, ...]) -> bool:
    """A file of this language that is not a copy inside a build directory."""
    return rel.endswith(extensions) and not in_build_dir(root, rel)


def last_line(output: str) -> str:
    """The last non-blank line of a tool's output, to show with a failure."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "no output"
