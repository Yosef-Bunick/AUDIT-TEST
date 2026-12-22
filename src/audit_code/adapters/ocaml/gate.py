"""OCaml's rungs of the gate ladder (``audit-test gate``).

The same ladder where a toolchain-free equivalent exists: G0 via the
tree-sitter grammar, G1 via the portable OCaml rules (wiring/phd/runtime,
incl. the AST pass) at HEAD vs with-changes, G2 via `dune test`, G3 via
bisect_ppx coverage when the project opts in with
(instrumentation (backend bisect_ppx)). There is no OCaml G4 (mutation).
Whatever cannot run is reported as NOT proven — never counted as a pass.

Tree-sitter modules are imported inside the steps, so the registry can load
this module without the grammar installed.
"""

import shutil
from pathlib import Path

from audit_code.adapters._language import GateContext, GateSteps
from audit_code.engines import lang_gate
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import uncovered

_ML_EXT = (".ml", ".mli")


def _is_ml_source(root: Path, rel: str) -> bool:
    """An OCaml source file — not a copy in dune's _build/ or a local _opam/
    switch, which show up as untracked when a project does not ignore them."""
    return lang_gate.is_source(root, rel, _ML_EXT)


def _ocaml_syntax(ml_changed: list[str], ctx: GateContext) -> tuple[bool, str]:
    """G0 for OCaml: every changed .ml/.mli must parse (cppo sources skipped)."""
    try:
        from audit_code.adapters.ocaml.phd import parse_errors
    except ModuleNotFoundError:
        return False, f"cannot check (fail-closed): {missing_note('ocaml')}"
    return lang_gate.syntax(ml_changed, ctx, "OCaml", parse_errors)


def _dune_test(shadow: Path, ctx: GateContext) -> tuple[bool, str]:
    """G2 for OCaml. No dune / no dune-project = the suite cannot run, which
    is a failure (fail-closed), never a pass."""
    if not (shadow / "dune-project").exists():
        return False, "no dune-project — OCaml suite cannot run (fail-closed)"
    if not shutil.which("dune"):
        return False, "dune not installed — OCaml suite cannot run (fail-closed)"
    rc, _out = ctx.run(
        ["dune", "test", "--root", "."], shadow, timeout=ctx.suite_timeout
    )
    if rc == 0:
        return True, "dune test passed"
    return False, f"dune test failed (exit {rc}) - run `dune test` for detail"


def _ocaml_g3(shadow: Path, ml_src: dict, cov: dict) -> tuple[bool, str]:
    """Every changed function / line in non-test .ml must run under the suite."""
    from audit_code.adapters.ocaml.coverage import function_spans

    # dune instruments top-level values too, so a .ml with no functions must
    # still show up in the report
    missed = uncovered(
        shadow, cov, ml_src, function_spans, absent_without_functions=True
    )
    return lang_gate.execution("OCaml", "dune test", missed)


def _run_ocaml_gates(
    shadow: Path, changed: dict, args, severity: str | None, ctx: GateContext
) -> tuple[dict, list[str]]:
    """G1 static regression, G2 `dune test`, G3 coverage — OCaml.

    Returns (verdicts, unproven): what could not be checked at all, which the
    final verdict must name instead of implying it was proven."""
    from audit_code.adapters.ocaml.coverage import collect, is_test_file

    verdicts: dict = {}
    unproven: list[str] = []
    verdicts["G1 ocaml-static"] = lang_gate.static_regression(
        shadow, "ocaml", "OCaml", args, severity, ctx
    )
    print("G2: dune test in shadow worktree ...")
    verdicts["G2 dune-test"] = _dune_test(shadow, ctx)
    ml_src = {
        rel: lines
        for rel, lines in changed.items()
        if rel.endswith(".ml") and _is_ml_source(shadow, rel) and not is_test_file(rel)
    }
    if not ml_src:
        return verdicts, unproven
    if not verdicts["G2 dune-test"][0]:
        unproven.append("G3/G4 (need a green `dune test` first)")
        return verdicts, unproven
    print("G3: changed OCaml code under bisect_ppx coverage ...")
    cov, why = collect(
        shadow, lambda c, cwd, t, e: ctx.run(c, cwd, t, e), ctx.suite_timeout
    )
    if cov is None:
        unproven.append(f"G3 execution proof ({why})")
    else:
        verdicts["G3 ocaml-execution"] = _ocaml_g3(shadow, ml_src, cov)
    if not args.fast:
        unproven.append("G4 mutation testing (not available for OCaml)")
    return verdicts, unproven


GATE = GateSteps(
    label="OCaml",
    is_source=_is_ml_source,
    syntax=_ocaml_syntax,
    run=_run_ocaml_gates,
)
