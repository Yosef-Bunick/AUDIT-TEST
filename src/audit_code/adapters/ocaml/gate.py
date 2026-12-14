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
import subprocess
from pathlib import Path

from audit_code.adapters._language import GateContext, GateSteps
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.config import ADAPTER_EXCLUDE_DIRS

_ML_EXT = (".ml", ".mli")
_SEV_ORDER = {"HIGH": 3, "MEDIUM": 2, "INFO": 1}


def _is_ml_source(rel: str) -> bool:
    """An OCaml source file — not a copy in dune's _build/ or a local _opam/
    switch, which show up as untracked when a project does not ignore them."""
    return rel.endswith(_ML_EXT) and not any(
        part in ADAPTER_EXCLUDE_DIRS for part in Path(rel).parts
    )


def _ocaml_syntax(ml_changed: list[str], ctx: GateContext) -> tuple[bool, str]:
    """G0 for OCaml: every changed .ml/.mli must parse (cppo sources skipped)."""
    try:
        from audit_code.adapters.ocaml.phd import parse_errors
    except ModuleNotFoundError:
        return False, "tree_sitter_ocaml not installed — cannot check (fail-closed)"
    root = ctx.root
    paths = [root / r for r in ml_changed if (root / r).exists()]
    errors = [
        f"{p.relative_to(root).as_posix()}:{line} {msg}"
        for p, line, msg in parse_errors(paths, configured_encoding(root))
    ]
    if errors:
        return False, "; ".join(errors[:5])
    return True, f"all {len(paths)} changed OCaml file(s) parse"


def _ocaml_static(tree: Path, severity: str | None) -> dict | None:
    """{kind: count} of OCaml findings at/above *severity*; None = crashed."""
    from audit_code.engines.polyglot import engine as polyglot

    floor = _SEV_ORDER.get(severity or "INFO", 1)
    files = polyglot.detect(tree).get("ocaml", [])
    counts = {}
    try:
        for kind in ("wiring", "phd", "runtime"):
            res = polyglot.run(kind, tree, "ocaml", files)
            counts[f"ocaml-{kind}"] = sum(
                _SEV_ORDER.get(getattr(f.severity, "value", f.severity), 0) >= floor
                for f in res.findings
            )
    except Exception as exc:  # audit: ok (fail-closed: crash = gate failure)
        print(f"  ocaml static audit crashed: {exc!r}")
        return None
    return counts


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
    from audit_code.adapters.ocaml.coverage import uncovered

    funcs, dead, absent = uncovered(shadow, cov, ml_src)
    if not funcs and not dead and not absent:
        return True, "all changed OCaml functions + lines execute under dune test"
    parts = []
    if funcs:
        parts.append(
            f"{len(funcs)} changed function(s) NEVER run: "
            + "; ".join(f"{r}:{ln} {n}" for r, ln, n in funcs[:5])
        )
    parts += [
        f"{r}: {len(ls)} changed line(s) never run {ls[:4]}" for r, ls in dead.items()
    ]
    parts += [f"{r}: absent from coverage (not instrumented?)" for r in absent]
    return False, " | ".join(parts[:5])


def _ocaml_g1(shadow: Path, args, severity: str | None, ctx: GateContext) -> tuple:
    """G1: OCaml findings at HEAD vs with the changes; any increase fails."""
    if args.no_static:
        return True, "skipped (--no-static)"
    print("G1: OCaml static audits at HEAD vs with-changes ...")
    head = shadow.parent / "head_ml"
    ctx.run(["git", "worktree", "add", "--detach", str(head), "HEAD"], ctx.root, 120)
    try:
        base = _ocaml_static(head, severity) or {}
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(head)],
            cwd=str(ctx.root),
            capture_output=True,
            timeout=60,
        )
    now = _ocaml_static(shadow, severity)
    if now is None:
        return False, "OCaml audit CRASHED — fail-closed"
    worse = {k: (base.get(k, 0), n) for k, n in now.items() if n > base.get(k, 0)}
    label = (severity or "INFO") + "+"
    return (
        not worse,
        (
            f"no new {label} OCaml findings"
            if not worse
            else ", ".join(f"{k}: {b}->{n}" for k, (b, n) in worse.items())
        ),
    )


def _run_ocaml_gates(
    shadow: Path, changed: dict, args, severity: str | None, ctx: GateContext
) -> tuple[dict, list[str]]:
    """G1 static regression, G2 `dune test`, G3 coverage — OCaml.

    Returns (verdicts, unproven): what could not be checked at all, which the
    final verdict must name instead of implying it was proven."""
    from audit_code.adapters.ocaml.coverage import collect, is_test_file

    verdicts: dict = {}
    unproven: list[str] = []
    verdicts["G1 ocaml-static"] = _ocaml_g1(shadow, args, severity, ctx)
    print("G2: dune test in shadow worktree ...")
    verdicts["G2 dune-test"] = _dune_test(shadow, ctx)
    ml_src = {
        rel: lines
        for rel, lines in changed.items()
        if rel.endswith(".ml") and _is_ml_source(rel) and not is_test_file(rel)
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
