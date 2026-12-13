"""ocaml-mutation integration — OCaml's counterpart of quality's Q8 (opt-in).

Injects type-preserving mutants (comparisons, ``&&``/``||``, ``+``/``-``,
``true``/``false``, integer off-by-one) into non-test ``.ml`` files, re-runs
``dune test`` for each and reports every mutant the tests did not catch as
INFO, like Q8. Slow — one ``dune test`` per mutant, capped — so it never runs
by default: name it (``audit-test ocaml-mutation``). Needs dune and a
dune-project; otherwise an honest SKIP.
"""

import shutil
import subprocess
from pathlib import Path

from audit_code.models import AuditResult, AuditStatus, Finding, Severity

AUDIT_ID = "ocaml-mutation"
MAX_MUTANTS = 60
MUTANT_TIMEOUT = 300


def _run(cmd, cwd):
    try:
        p = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=MUTANT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return -1, "timeout"  # a hung mutant is a detected one
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _skip(reason: str, tool_missing: bool = False) -> AuditResult:
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.SKIP,
        tool_missing=tool_missing,
        stdout=f"SKIP: {reason}",
    )


def run(target_root, timeout=3600):
    root = Path(target_root)
    if not shutil.which("dune"):
        return _skip("dune not installed", tool_missing=True)
    if not (root / "dune-project").exists():
        return _skip("no dune-project — `dune test` cannot run")
    try:
        from audit_code import polyglot
        from audit_code.adapters.ocaml.coverage import is_test_file, mutation_test
    except ModuleNotFoundError:
        return _skip("tree_sitter_ocaml not installed")
    rc, _out = _run(["dune", "test", "--root", "."], root)
    if rc != 0:
        return _skip(f"`dune test` is not green before mutation (exit {rc})")
    ml_src = {
        rel: None
        for p in polyglot.detect(root).get("ocaml", [])
        if p.suffix == ".ml" and not is_test_file(rel := p.relative_to(root).as_posix())
    }
    res = mutation_test(root, ml_src, _run, MAX_MUTANTS)
    if res is None:
        return AuditResult(
            audit_id=AUDIT_ID, status=AuditStatus.PASS, stdout="no mutation sites"
        )
    killed, survivors = res
    findings = [
        Finding(
            rule_id="ocaml-mutant-survived",
            severity=Severity.INFO,
            message=f"mutant [{was} -> {now}] survived `dune test`",
            file=rel,
            line=line,
            language="ocaml",
            source=AUDIT_ID,
        )
        for rel, line, was, now in survivors
    ]
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.PASS,
        findings=findings,
        stdout=f"killed: {killed}   survived: {len(survivors)}",
    )
