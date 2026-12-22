"""C/C++ line coverage, for the gate's G3 and the ``cpp-coverage`` audit.

Builds the CMake project once more with ``--coverage`` and reads the counts
with gcov. That is GCC's format, so any other compiler gives no coverage and
the reason is reported instead.
"""

import json
from pathlib import Path

from audit_code.adapters.base import which
from audit_code.adapters.cpp.cmake import CMakeBuild
from audit_code.adapters.cpp.phd import PARSER, TEST_MACROS, function_name
from audit_code.adapters.cpp.source import is_test_file
from audit_code.engines.line_coverage import Coverage, Span, relative_to_root
from audit_code.engines.polyglot.treepack import has_code, node_line, walk

_GCOV_BATCH = 50  # object files per gcov run, to stay under argv limits


def _gcov_for(compiler: str) -> str | None:
    """The gcov that belongs to *compiler*: versions must match exactly."""
    path = Path(compiler)
    for gnu in ("g++", "gcc", "c++", "cc"):
        if gnu in path.name:
            beside = path.with_name(path.name.replace(gnu, "gcov", 1))
            if beside.is_file():
                return str(beside)
            break
    return which("gcov")


def parse_gcov(output: str, root: Path) -> Coverage:
    """gcov's JSON (one document per line); files outside *root* are dropped.
    A line compiled into several objects counts as run if any of them ran it."""
    cov: Coverage = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            report = json.loads(line)
        except ValueError:
            continue
        base = Path(report.get("current_working_directory", root))
        for entry in report.get("files", []):
            rel = relative_to_root(entry["file"], root, base)
            if rel is None:
                continue
            hits = cov.setdefault(rel, {})
            for item in entry.get("lines", []):
                n = item["line_number"]
                hits[n] = hits.get(n, 0) + item["count"]
    return cov


def collect(
    root: Path, projects: list[Path], build_root: Path, run, timeout: int = 1800
) -> tuple[Coverage | None, str]:
    """Build and test each project with coverage on: ``(coverage, "")`` with
    paths relative to *root*, or ``(None, reason)``."""
    if not which("cmake") or not which("ctest"):
        return None, "cmake not installed"
    if not projects:
        return None, "no CMakeLists.txt — nothing to build under coverage"
    merged: Coverage = {}
    for i, project in enumerate(projects):
        build = CMakeBuild(project, build_root / str(i), run, timeout)
        failed = build.prove(coverage=True)
        compiler_id, compiler = build.compiler()
        if compiler_id and compiler_id != "GNU":
            return (
                None,
                f"line coverage needs GCC, this project builds with {compiler_id}",
            )
        if failed:
            return None, f"under coverage, {failed}"
        gcov = _gcov_for(compiler)
        if not gcov:
            return None, "gcov not installed"
        # .gcno, not .gcda: a file no test touched has no counts, only notes.
        # Relative paths: gcov cannot open long absolute ones on Windows.
        notes = sorted(
            p.relative_to(build.binary).as_posix() for p in build.binary.rglob("*.gcno")
        )
        for at in range(0, len(notes), _GCOV_BATCH):
            cmd = [gcov, "--json-format", "--stdout", *notes[at : at + _GCOV_BATCH]]
            rc, out = run(cmd, build.binary, timeout, None)
            if rc != 0:
                return None, f"gcov failed (exit {rc}): {' '.join(out.split())[-200:]}"
            for rel, hits in parse_gcov(out, root).items():
                known = merged.setdefault(rel, {})
                for n, count in hits.items():
                    known[n] = known.get(n, 0) + count
    return merged, ""


def production_functions(src: bytes) -> list:
    """function_definition nodes that ship and have a body to run."""
    return [
        n
        for n in walk(PARSER.parse(src).root_node)
        if n.type == "function_definition"
        and function_name(n, src) not in TEST_MACROS
        and (body := n.child_by_field_name("body")) is not None
        and has_code(body)
    ]


def function_spans(src: bytes) -> list[Span]:
    """``(name, first line, last line)`` of every function that ships."""
    return [
        (function_name(n, src), node_line(n), n.end_point[0] + 1)
        for n in production_functions(src)
    ]


def production_files(root: Path, changed: dict) -> dict:
    """*changed* without test files and deleted ones."""
    return {
        rel: lines
        for rel, lines in changed.items()
        if not is_test_file(rel) and (root / rel).is_file()
    }
