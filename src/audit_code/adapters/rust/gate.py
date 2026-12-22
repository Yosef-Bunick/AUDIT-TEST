"""Rust's rungs of the gate ladder (``audit-test gate``).

G0 the tree-sitter grammar, G1 the Rust rules at HEAD vs with-changes, G2
`cargo test`, G3 line coverage from `cargo llvm-cov`, G4 mutants in the
changed lines, compiled and tested with cargo. Whatever cannot run is reported
as NOT proven — never counted as a pass.

Tree-sitter modules are imported inside the steps, so the registry can load
this module without the grammar installed.
"""

from pathlib import Path

from audit_code.adapters._language import GateContext, GateSteps, Verdict
from audit_code.adapters.base import which
from audit_code.adapters.rust.cargo import cargo_test, project_dirs
from audit_code.core.audit_config import MUTANT_TEST_TIMEOUT
from audit_code.engines import lang_gate
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import uncovered

_EXT = (".rs",)


def _is_source(root: Path, rel: str) -> bool:
    return lang_gate.is_source(root, rel, _EXT)


def _syntax(changed: list[str], ctx: GateContext) -> Verdict:
    try:
        from audit_code.adapters.rust.phd import parse_errors
    except ModuleNotFoundError:
        return False, f"cannot check (fail-closed): {missing_note('rust')}"
    return lang_gate.syntax(changed, ctx, "Rust", parse_errors)


def _suite(projects: list[Path], loose: list[str], ctx: GateContext) -> Verdict:
    """G2: no cargo, or a file outside any crate, is a failure, never a pass."""
    if loose:
        return False, f"no Cargo.toml above {loose[0]} — cannot test it (fail-closed)"
    if not which("cargo"):
        return False, "cargo not installed — Rust suite cannot run (fail-closed)"
    for project in projects:
        rc, out = ctx.run(cargo_test(), project, timeout=ctx.suite_timeout)
        if rc != 0:
            why = lang_gate.last_line(out)
            return False, f"cargo test failed (exit {rc}): {why}"
    return True, "cargo test passed"


def _run(
    shadow: Path, changed: dict, args, severity: str | None, ctx: GateContext
) -> tuple[dict[str, Verdict], list[str]]:
    from audit_code.adapters.rust.coverage import (
        collect,
        function_spans,
        production_functions,
        production_lines,
    )

    verdicts: dict[str, Verdict] = {}
    unproven: list[str] = []
    ours = {
        rel: lines
        for rel, lines in changed.items()
        if _is_source(shadow, rel) and (shadow / rel).exists()
    }
    verdicts["G1 rust-static"] = lang_gate.static_regression(
        shadow, "rust", "Rust", args, severity, ctx
    )
    print("G2: cargo test in shadow worktree ...")
    projects, loose = project_dirs(shadow, list(ours))
    verdicts["G2 cargo-test"] = _suite(projects, loose, ctx)
    production = production_lines(shadow, ours)
    if not production:
        return verdicts, unproven
    if not verdicts["G2 cargo-test"][0]:
        return verdicts, ["G3/G4 (need a green `cargo test` first)"]

    print("G3: changed Rust code under cargo llvm-cov ...")
    cov, why = collect(shadow, projects, ctx.run, ctx.suite_timeout)
    if cov is None:
        unproven.append(f"G3 execution proof ({why})")
    else:
        missed = uncovered(shadow, cov, production, function_spans)
        verdicts["G3 rust-execution"] = lang_gate.execution(
            "Rust", "cargo test", missed
        )
        unproven += lang_gate.unmeasured_note(missed)

    if args.fast:
        verdicts["G4 rust-mutation"] = (True, "skipped (--fast)")
        return verdicts, unproven

    def cargo(*flags: str) -> int:
        """First non-zero exit over the changed projects."""
        for project in projects:
            rc, _out = ctx.run(cargo_test(*flags), project, timeout=MUTANT_TEST_TIMEOUT)
            if rc != 0:
                return rc
        return 0

    verdict, notes = lang_gate.mutation(
        shadow,
        lang_gate.changed_mutants(shadow, production, production_functions),
        lambda: cargo("--no-run") == 0,
        cargo,
        args.kill,
    )
    if verdict is not None:
        verdicts["G4 rust-mutation"] = verdict
    return verdicts, unproven + notes


GATE = GateSteps(label="Rust", is_source=_is_source, syntax=_syntax, run=_run)
