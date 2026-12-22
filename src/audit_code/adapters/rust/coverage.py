"""Rust line coverage, for the gate's G3 and the ``rust-coverage`` audit.

``cargo llvm-cov`` runs the suite instrumented and writes an lcov report. It
is an opt-in install (``cargo install cargo-llvm-cov``); without it there is
no coverage, and the reason is reported instead.
"""

import tempfile
from pathlib import Path

from audit_code.adapters.base import which
from audit_code.adapters.rust.phd import PARSER, function_name
from audit_code.adapters.rust.source import is_test_file, lines_in_tests
from audit_code.engines.line_coverage import Coverage, Span, parse_lcov
from audit_code.engines.polyglot.treepack import has_code, node_line, walk


def collect(
    root: Path, projects: list[Path], run, timeout: int = 1800
) -> tuple[Coverage | None, str]:
    """Run each project's suite under coverage: ``(coverage, "")`` with paths
    relative to *root*, or ``(None, reason)``.

    *run(cmd, cwd, timeout, env)* → ``(rc, output)``.
    """
    cargo = which("cargo")
    if not cargo or not which("cargo-llvm-cov"):
        return None, "cargo-llvm-cov not installed (cargo install cargo-llvm-cov)"
    if not projects:
        return None, "no Cargo.toml — nothing to run under coverage"
    merged: Coverage = {}
    with tempfile.TemporaryDirectory(prefix="audit_llvm_cov_") as tmp:
        for i, project in enumerate(projects):
            report = Path(tmp) / f"{i}.lcov"
            cmd = [cargo, "llvm-cov", "--workspace", "--lcov"]
            rc, out = run([*cmd, "--output-path", str(report)], project, timeout, None)
            if rc != 0 or not report.exists():
                tail = " ".join(out.split())[-200:]
                return None, f"cargo llvm-cov failed (exit {rc}): {tail}"
            merged.update(
                parse_lcov(report.read_text(encoding="utf-8", errors="replace"), root)
            )
    return merged, ""


def production_functions(src: bytes) -> list:
    """function_item nodes that ship: not tests, and with a body to run."""
    tests = lines_in_tests(src.decode("utf-8", errors="replace"))
    return [
        n
        for n in walk(PARSER.parse(src).root_node)
        if n.type == "function_item"
        and node_line(n) not in tests
        and (body := n.child_by_field_name("body")) is not None
        and has_code(body)
    ]


def function_spans(src: bytes) -> list[Span]:
    """``(name, first line, last line)`` of every function that ships."""
    return [
        (function_name(n, src), node_line(n), n.end_point[0] + 1)
        for n in production_functions(src)
    ]


def production_lines(
    root: Path, changed: dict[str, set[int] | None]
) -> dict[str, set[int] | None]:
    """*changed* without test files and without the lines of inline tests."""
    kept: dict[str, set[int] | None] = {}
    for rel, lines in changed.items():
        if is_test_file(rel) or not (root / rel).exists():
            continue
        if lines is None:
            kept[rel] = None
            continue
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        left = lines - lines_in_tests(text)
        if left:
            kept[rel] = left
    return kept
