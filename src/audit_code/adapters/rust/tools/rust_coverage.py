"""rust-coverage integration — functions that never execute under the tests.

Rust's counterpart of quality's Q5: runs the suite under ``cargo llvm-cov``
and flags every shipping function whose instrumented lines all have zero hits.
MEDIUM, like Q5. Without cargo-llvm-cov this is an honest SKIP.
"""

from pathlib import Path

from audit_code.adapters.base import iter_source_files, run_tool
from audit_code.adapters.rust.cargo import project_dirs
from audit_code.core.models import AuditResult, AuditStatus
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import coverage_audit

AUDIT_ID = "rust-coverage"


def _run(cmd, cwd, timeout, env):
    rc, out, err = run_tool(cmd, Path(cwd), timeout, env)
    return rc, out + err


def run(target_root, timeout=1800):
    root = Path(target_root).resolve()
    try:
        from audit_code.adapters.rust.coverage import collect, function_spans
    except ModuleNotFoundError:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            stdout=f"SKIP: {missing_note('rust')}",
        )
    from audit_code.adapters.rust.source import is_test_file

    sources = [
        p.relative_to(root).as_posix() for p in iter_source_files(root, (".rs",))
    ]
    projects, _loose = project_dirs(root, sources)
    collected = collect(root, projects, _run, timeout)
    files = [
        rel
        for rel in collected[0] or ()
        if not is_test_file(rel) and (root / rel).is_file()
    ]
    return coverage_audit(
        AUDIT_ID, "Rust", "cargo test", root, collected, files, function_spans
    )
