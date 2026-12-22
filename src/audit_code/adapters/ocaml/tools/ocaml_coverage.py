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
from audit_code.core.models import AuditResult, AuditStatus
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import coverage_audit

AUDIT_ID = "ocaml-coverage"


def _run(cmd, cwd, timeout, env):
    rc, out, err = run_tool(cmd, Path(cwd), timeout, env)
    return rc, out + err


def run(target_root, timeout=1800):
    root = Path(target_root)
    try:
        from audit_code.adapters.ocaml.coverage import (
            collect,
            function_spans,
            is_test_file,
        )
    except ModuleNotFoundError:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            stdout=f"SKIP: {missing_note('ocaml')}",
        )
    collected = collect(root, _run, timeout)
    files = [
        rel
        for rel in collected[0] or ()
        if rel.endswith(".ml") and not is_test_file(rel) and (root / rel).exists()
    ]
    return coverage_audit(
        AUDIT_ID, "OCaml", "dune test", root, collected, files, function_spans
    )
