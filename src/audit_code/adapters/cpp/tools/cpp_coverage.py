"""cpp-coverage integration — functions that never execute under the tests.

C and C++'s counterpart of quality's Q5: builds the CMake project with
coverage on, runs ctest and flags every function whose instrumented lines all
have zero hits. MEDIUM, like Q5. It compiles the whole project, so it runs
only when selected by name; without CMake or GCC it is an honest SKIP.
"""

import tempfile
from pathlib import Path

from audit_code.adapters.base import run_tool
from audit_code.core.models import AuditResult, AuditStatus
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import coverage_audit

AUDIT_ID = "cpp-coverage"


def _run(cmd, cwd, timeout, env):
    rc, out, err = run_tool(cmd, Path(cwd), timeout, env)
    return rc, out + "\n" + err


def run(target_root, timeout=1800):
    root = Path(target_root).resolve()
    try:
        from audit_code.adapters.cpp.coverage import (
            collect,
            function_spans,
            production_files,
        )
    except ModuleNotFoundError:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            stdout=f"SKIP: {missing_note('cpp')}",
        )
    projects = [root] if (root / "CMakeLists.txt").is_file() else []
    with tempfile.TemporaryDirectory(
        prefix="audit_gcov_", ignore_cleanup_errors=True
    ) as tmp:
        collected = collect(root, projects, Path(tmp), _run, timeout)
    files = production_files(root, dict.fromkeys(collected[0] or ()))
    return coverage_audit(
        AUDIT_ID, "C/C++", "ctest", root, collected, files, function_spans
    )
