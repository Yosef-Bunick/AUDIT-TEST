"""ocaml-coverage integration — functions that never execute under the tests.

OCaml's counterpart of quality's Q5: runs the suite instrumented with
bisect_ppx (``dune runtest --instrument-with bisect_ppx``), reads the
Cobertura report, and flags every function-shaped ``let`` in non-test code
whose instrumented lines all have zero hits. MEDIUM, like Q5. The project must
opt in with ``(instrumentation (backend bisect_ppx))`` in a dune stanza;
without that, or without dune / bisect-ppx-report, this is an honest SKIP.
"""

from pathlib import Path

from audit_code.adapters.base import run_tool
from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity

AUDIT_ID = "ocaml-coverage"


def _run(cmd, cwd, timeout, env):
    rc, out, err = run_tool(cmd, Path(cwd), timeout, env)
    return rc, out + err


def never_run(root: Path, cov: dict) -> list[Finding]:
    """One MEDIUM finding per non-test function with zero hits on every line."""
    from audit_code.adapters.ocaml.coverage import is_test_file, uncovered

    ml_src = {
        rel: None
        for rel in cov
        if rel.endswith(".ml") and not is_test_file(rel) and (root / rel).exists()
    }
    funcs, _dead, _absent = uncovered(root, cov, ml_src)
    return [
        Finding(
            rule_id="ocaml-never-run",
            severity=Severity.MEDIUM,
            message=f"{name} never executes under `dune test`",
            file=rel,
            line=line,
            language="ocaml",
            source=AUDIT_ID,
        )
        for rel, line, name in funcs
    ]


def run(target_root, timeout=1800):
    root = Path(target_root)
    try:
        from audit_code.adapters.ocaml.coverage import collect
    except ModuleNotFoundError:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            stdout="SKIP: tree_sitter_ocaml not installed",
        )
    cov, why = collect(root, _run, timeout)
    if cov is None:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            tool_missing="not installed" in why,
            stdout=f"SKIP: {why}",
        )
    findings = never_run(root, cov)
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.WARN if findings else AuditStatus.PASS,
        findings=findings,
        stdout=(
            f"{len(findings)} OCaml function(s) never run under the suite"
            if findings
            else f"every instrumented OCaml function runs ({len(cov)} files)"
        ),
    )
