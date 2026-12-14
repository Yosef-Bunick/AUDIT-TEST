"""ocamlformat integration — OCaml formatter (format drift only).

Driven via `dune build @fmt`, the standard project-wide entry point: dune walks
every library and executable and diffs ocamlformat's output against the source.
ocamlformat only formats projects that opt in with a `.ocamlformat` file, so
without one this is an honest SKIP rather than a pass. A missing ocamlformat
binary is checked up front: dune would otherwise exit 1 ("program not found"),
which is indistinguishable from real drift.
"""

import shutil
from pathlib import Path

from audit_code.core._tool_runner import _run_tool
from audit_code.core.models import AuditResult, AuditStatus, Severity

AUDIT_ID = "ocamlformat"


def _skip(reason: str, tool_missing: bool = False) -> AuditResult:
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.SKIP,
        tool_missing=tool_missing,
        stdout=f"SKIP: {reason}",
    )


def run(target_root, timeout=300):
    root = Path(target_root)
    if not (root / ".ocamlformat").exists():
        return _skip("no .ocamlformat — project has not opted in to ocamlformat")
    if not shutil.which("ocamlformat"):
        return _skip("ocamlformat not installed", tool_missing=True)
    # dune @fmt exits 1 when any file would be reformatted. Cosmetic → MEDIUM.
    return _run_tool(
        "dune",
        ["dune", "build", "@fmt", "--root", "."],
        AUDIT_ID,
        root,
        timeout,
        severity=Severity.MEDIUM,
        violation_codes={1},
    )
