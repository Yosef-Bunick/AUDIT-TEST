"""C and C++'s rungs of the gate ladder (``audit-test gate``).

G0 the tree-sitter grammar, G1 the C/C++ rules at HEAD vs with-changes, G2 a
CMake build and `ctest`, G3 line coverage from gcov (GCC builds), G4 mutants in
the changed lines, rebuilt and tested. Whatever cannot run is reported as NOT
proven — never counted as a pass.

Tree-sitter modules are imported inside the steps, so the registry can load
this module without the grammar installed.
"""

from pathlib import Path

from audit_code.adapters._language import GateContext, GateSteps, Verdict
from audit_code.adapters.base import which
from audit_code.adapters.cpp.cmake import CMakeBuild, project_dir
from audit_code.adapters.cpp.source import EXTENSIONS
from audit_code.core.audit_config import MUTANT_TEST_TIMEOUT
from audit_code.engines import lang_gate
from audit_code.engines.extras import missing_note
from audit_code.engines.line_coverage import uncovered


def _is_source(root: Path, rel: str) -> bool:
    return lang_gate.is_source(root, rel, EXTENSIONS)


def _syntax(changed: list[str], ctx: GateContext) -> Verdict:
    """G0. The grammar does not run the preprocessor, so macros can look like
    syntax errors: in a CMake project, those files are left to G2's compiler."""
    try:
        from audit_code.adapters.cpp.phd import parse_errors
    except ModuleNotFoundError:
        return False, f"cannot check (fail-closed): {missing_note('cpp')}"
    ok, detail = lang_gate.syntax(changed, ctx, "C/C++", parse_errors)
    if ok or not all(project_dir(ctx.root, rel) for rel in changed):
        return ok, detail
    return True, f"left to the compiler in G2, the grammar cannot read: {detail}"


def _suite(
    shadow: Path, rels: list[str], ctx: GateContext
) -> tuple[Verdict, list[CMakeBuild]]:
    """G2: what cannot be built and tested is a failure, never a pass."""
    projects: list[Path] = []
    for rel in rels:
        project = project_dir(shadow, rel)
        if project is None:
            return (
                False,
                f"no CMakeLists.txt above {rel} — cannot build or test it "
                "(fail-closed)",
            ), []
        if project not in projects:
            projects.append(project)
    if not which("cmake") or not which("ctest"):
        return (False, "cmake not installed — cannot build or test (fail-closed)"), []
    builds = [
        CMakeBuild(p, shadow.parent / "cpp_build" / str(i), ctx.run, ctx.suite_timeout)
        for i, p in enumerate(projects)
    ]
    for build in builds:
        failed = build.prove()
        if failed:
            return (False, failed), builds
    return (True, "cmake build and ctest passed"), builds


def _run(
    shadow: Path, changed: dict, args, severity: str | None, ctx: GateContext
) -> tuple[dict[str, Verdict], list[str]]:
    from audit_code.adapters.cpp.coverage import (
        collect,
        function_spans,
        production_files,
        production_functions,
    )

    verdicts: dict[str, Verdict] = {}
    unproven: list[str] = []
    ours = {
        rel: lines
        for rel, lines in changed.items()
        if _is_source(shadow, rel) and (shadow / rel).exists()
    }
    verdicts["G1 cpp-static"] = lang_gate.static_regression(
        shadow, "cpp", "C/C++", args, severity, ctx
    )
    print("G2: cmake build and ctest in shadow worktree ...")
    verdicts["G2 ctest"], builds = _suite(shadow, list(ours), ctx)
    production = production_files(shadow, ours)
    if not production:
        return verdicts, unproven
    if not verdicts["G2 ctest"][0]:
        return verdicts, ["G3/G4 (need a green build and `ctest` first)"]

    print("G3: changed C/C++ code under gcov ...")
    projects = [b.source for b in builds]
    cov, why = collect(
        shadow, projects, shadow.parent / "cpp_cov", ctx.run, ctx.suite_timeout
    )
    if cov is None:
        unproven.append(f"G3 execution proof ({why})")
    else:
        missed = uncovered(shadow, cov, production, function_spans)
        verdicts["G3 cpp-execution"] = lang_gate.execution("C/C++", "ctest", missed)
        unproven += lang_gate.unmeasured_note(missed)

    if args.fast:
        verdicts["G4 cpp-mutation"] = (True, "skipped (--fast)")
        return verdicts, unproven
    verdict, notes = lang_gate.mutation(
        shadow,
        lang_gate.changed_mutants(shadow, production, production_functions),
        lambda: all(b.build(MUTANT_TEST_TIMEOUT)[0] == 0 for b in builds),
        lambda: next((rc for b in builds if (rc := b.test(MUTANT_TEST_TIMEOUT)[0])), 0),
        args.kill,
    )
    if verdict is not None:
        verdicts["G4 cpp-mutation"] = verdict
    return verdicts, unproven + notes


GATE = GateSteps(label="C/C++", is_source=_is_source, syntax=_syntax, run=_run)
