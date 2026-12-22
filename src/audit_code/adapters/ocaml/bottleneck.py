"""OCaml's part of ``bottle``: static BOTTLE findings and `dune test` timing.

Tree-sitter modules are imported inside the steps, so the registry can load
this module without the grammar installed.
"""

from pathlib import Path

from audit_code.adapters._language import BottleneckSteps
from audit_code.engines.extras import missing_note


def _static(target: Path, files: list[Path]) -> dict[str, list[dict]]:
    """OCaml's BOTTLE1/BOTTLE2: sequential Lwt_list.*_s, and blocking calls
    inside Lwt/Eio functions — from the OCaml AST pass."""
    try:
        from audit_code.adapters.ocaml.phd import BOTTLENECK_RULES
        from audit_code.adapters.ocaml.phd import run as ocaml_ast
    except ModuleNotFoundError:
        return {}  # grammar missing: the phd audit already reports the SKIP
    found: dict[str, list[dict]] = {"BOTTLE1": [], "BOTTLE2": []}
    for f in ocaml_ast(target, files):
        cid = BOTTLENECK_RULES.get(f.rule_id)
        if cid:
            found[cid].append({"file": f.file, "line": f.line, "msg": f.message})
    return found


def _test_timing(target: Path) -> tuple[dict | None, str] | None:
    """`bottle tests` on a dune project: rank what `dune test` spawned."""
    if not (target / "dune-project").exists():
        return None
    try:
        from audit_code.adapters.ocaml.runtime_profile import dune_test_timing
    except ModuleNotFoundError:
        return None, f"SKIP: {missing_note('ocaml')}"
    from audit_code.adapters.python.quality import _run

    return dune_test_timing(target, lambda c, cwd, t: _run(c, cwd, timeout=t))


BOTTLENECK = BottleneckSteps(
    static=_static,
    test_timing=_test_timing,
    timing_title="dune test - slowest spawned commands",
)
