"""ocaml-mutation integration — OCaml's counterpart of quality's Q8 (opt-in).

Runs Mutaml (github.com/jmid/mutaml) over the project and reports every
mutant the test suite did not catch as INFO, like Q8. Slow, so it never runs
by default: name it (``audit-test ocaml-mutation``). Needs dune,
``mutaml-runner`` and a stanza with ``(instrumentation (backend mutaml))``;
otherwise an honest SKIP.
"""

from pathlib import Path

from audit_code.adapters.base import run_tool
from audit_code.models import AuditResult, AuditStatus, Finding, Severity

AUDIT_ID = "ocaml-mutation"
RUN_TIMEOUT = 3600  # the instrumented build, or Mutaml's whole run


def _run(cmd, cwd):
    rc, out, err = run_tool(cmd, Path(cwd), RUN_TIMEOUT)
    return rc, out + err


def run(target_root, timeout=RUN_TIMEOUT):
    root = Path(target_root)
    try:
        from audit_code.adapters.ocaml import mutaml
    except ModuleNotFoundError:
        return AuditResult(
            audit_id=AUDIT_ID, status=AuditStatus.SKIP, stdout="SKIP: missing module"
        )
    results, why = mutaml.run(root, _run)
    if results is None:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            tool_missing="not installed" in why,
            stdout=f"SKIP: {why}",
        )
    survivors = [r for r in results if not r[3]]
    findings = [
        Finding(
            rule_id="ocaml-mutant-survived",
            severity=Severity.INFO,
            message=f"mutant [{repl}] survived the test suite",
            file=rel,
            line=line,
            language="ocaml",
            source=AUDIT_ID,
        )
        for rel, line, repl, _killed in survivors
    ]
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.PASS,
        findings=findings,
        stdout=(
            f"Mutaml   killed: {len(results) - len(survivors)}"
            f"   survived: {len(survivors)}"
        ),
    )
