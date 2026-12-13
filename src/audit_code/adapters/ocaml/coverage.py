"""OCaml coverage (bisect_ppx) and mutation sites — the toolchain side of the
gate's G3/G4 and the ``ocaml-coverage`` step, OCaml's counterpart of Q5.

Coverage needs the project to opt in — a dune stanza with
``(instrumentation (backend bisect_ppx))`` — plus ``dune`` and
``bisect-ppx-report`` on PATH. Then ``dune runtest --instrument-with
bisect_ppx`` writes ``.coverage`` files and ``bisect-ppx-report cobertura``
turns them into standard Cobertura XML, read here as ``{file: {line: hits}}``.
Any missing piece is reported as a reason string, never as coverage.

Mutation sites are type-preserving swaps on tree-sitter nodes (comparisons,
``&&``/``||``, ``+``/``-``, ``true``/``false``, integer off-by-one), so a
mutant still compiles and only the tests can kill it.
"""

import os
import re
import shutil
from pathlib import Path

import tree_sitter as ts
import tree_sitter_ocaml as tsocaml

from audit_code.adapters.ocaml.phd import _is_function_binding, _walk

_PARSER = ts.Parser(ts.Language(tsocaml.language_ocaml()))
_INSTRUMENTED = re.compile(r"\(\s*instrumentation\b[^;]*?\(\s*backend\s+bisect_ppx")
_CLASS = re.compile(r'<class\b[^>]*\bfilename="([^"]+)"')
_NUMBER = re.compile(r'\bnumber="(\d+)"')
_HITS = re.compile(r'\bhits="(\d+)"')
_SWAP = {
    "<": ">=", ">=": "<", ">": "<=", "<=": ">",
    "=": "<>", "<>": "=", "==": "!=", "!=": "==",
    "&&": "||", "||": "&&", "+": "-", "-": "+",
    "true": "false", "false": "true",
}  # fmt: skip
_SKIP_DIRS = {"_build", "_opam", ".git"}


def is_test_file(rel: str) -> bool:
    parts = Path(rel).parts
    stem = Path(rel).stem
    return (
        any(p in ("test", "tests", "lib_test", "test_suite") for p in parts[:-1])
        or stem.startswith("test_")
        or stem.endswith(("_test", "_tests"))
    )


def instrumented(root: Path) -> bool:
    """Does any dune file opt in to bisect_ppx instrumentation?"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        if "dune" in filenames:
            text = Path(dirpath, "dune").read_text(encoding="utf-8", errors="replace")
            if _INSTRUMENTED.search(re.sub(r";[^\n]*", "", text)):
                return True
    return False


def parse_cobertura(xml: str) -> dict[str, dict[int, int]]:
    """``{filename: {line: hits}}`` from Cobertura XML (regex, no XML parser:
    the format is flat and this avoids an XML-parsing attack surface)."""
    cov: dict[str, dict[int, int]] = {}
    current: dict[int, int] | None = None
    for m in re.finditer(r"<class\b[^>]*>|<line\b[^>]*>", xml):
        tag = m.group(0)
        cls = _CLASS.match(tag)
        if cls:
            current = cov.setdefault(cls.group(1).replace("\\", "/"), {})
            continue
        num, hits = _NUMBER.search(tag), _HITS.search(tag)  # any attribute order
        if num and hits and current is not None:
            n = int(num.group(1))
            current[n] = max(current.get(n, 0), int(hits.group(1)))
    return cov


def collect(root: Path, run, timeout: int = 1800):
    """Run the instrumented suite: ``(coverage, "")`` or ``(None, reason)``.

    *run(cmd, cwd, timeout, env)* → ``(rc, output)``.
    """
    dune, report = shutil.which("dune"), shutil.which("bisect-ppx-report")
    if not dune or not report:
        return None, "dune / bisect-ppx-report not installed"
    if not instrumented(root):
        return (
            None,
            "no dune stanza opts in with (instrumentation (backend bisect_ppx))",
        )
    out_dir = root / "_build" / "audit-bisect"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, BISECT_FILE=str(out_dir / "bisect"))
    rc, _out = run(
        [dune, "runtest", "--root", ".", "--force", "--instrument-with", "bisect_ppx"],
        root,
        timeout,
        env,
    )
    if rc != 0:
        return None, f"instrumented test run failed (exit {rc})"
    xml = out_dir / "cobertura.xml"
    rc, _out = run(
        [report, "cobertura", "--coverage-path", str(out_dir), str(xml)],
        root,
        300,
        None,
    )
    if rc != 0 or not xml.exists():
        return None, f"bisect-ppx-report failed (exit {rc})"
    return parse_cobertura(xml.read_text(encoding="utf-8", errors="replace")), ""


def function_spans(src: bytes) -> list[tuple[str, int, int]]:
    """``(name, first_line, last_line)`` of every function-shaped ``let``."""
    spans = []
    for n in _walk(_PARSER.parse(src).root_node):
        if n.type == "let_binding" and _is_function_binding(n):
            pat = n.child_by_field_name("pattern")
            name = src[pat.start_byte : pat.end_byte].decode() if pat else "?"
            spans.append((name, n.start_point[0] + 1, n.end_point[0] + 1))
    return spans


def mutation_sites(
    src: bytes, lines: set[int] | None
) -> list[tuple[int, int, str, int]]:
    """``(start_byte, end_byte, replacement, line)`` on *lines* (None = all)."""
    sites = []
    for n in _walk(_PARSER.parse(src).root_node):
        line = n.start_point[0] + 1
        if lines is not None and line not in lines:
            continue
        text = src[n.start_byte : n.end_byte].decode("utf-8", "replace")
        if n.type in ("rel_operator", "and_operator", "or_operator", "add_operator"):
            if text in _SWAP:
                sites.append((n.start_byte, n.end_byte, _SWAP[text], line))
        elif n.type == "boolean" and text in _SWAP:
            sites.append((n.start_byte, n.end_byte, _SWAP[text], line))
        elif n.type == "number" and text.isdigit() and 0 < int(text) < 1000:
            sites.append((n.start_byte, n.end_byte, str(int(text) + 1), line))
    return sites


def uncovered(root: Path, cov: dict, ml_src: dict):
    """Changed (or, with ``None`` line sets, all) code that never ran.

    *ml_src*: ``{rel: set(lines) | None}``. Returns ``(functions, dead_lines,
    absent)``: ``[(rel, line, name)]`` for functions whose instrumented lines
    all have zero hits, ``{rel: [lines]}`` for changed lines with zero hits,
    and the files missing from the report entirely.
    """
    functions: list[tuple[str, int, str]] = []
    dead_lines: dict[str, list[int]] = {}
    absent: list[str] = []
    for rel, lines in sorted(ml_src.items()):
        hits = cov.get(rel)
        if not hits:
            absent.append(rel)
            continue
        for name, a, b in function_spans((root / rel).read_bytes()):
            span = range(a, b + 1)
            if lines is not None and not any(ln in lines for ln in span):
                continue
            counts = [hits[ln] for ln in span if ln in hits]
            if counts and not any(counts):
                functions.append((rel, a, name))
        dead = sorted(ln for ln in (lines or ()) if hits.get(ln) == 0)
        if dead:
            dead_lines[rel] = dead
    return functions, dead_lines, absent


def mutation_test(root: Path, ml_src: dict, run, cap: int):
    """Inject each mutant on *ml_src* lines, run ``dune test``, revert.

    *run(cmd, cwd)* → ``(rc, output)``; rc 0 means the tests passed with the
    mutant in place (it SURVIVED); anything else — a failing test, a mutant
    that no longer builds, a timeout — kills it. Returns ``(killed, survivors)``
    with survivors as ``(rel, line, was, now)``, or ``None`` with no sites.
    """
    mutants = []
    for rel, lines in sorted(ml_src.items()):
        src = (root / rel).read_bytes()
        mutants += [(rel, *site) for site in mutation_sites(src, lines)]
    if not mutants:
        return None
    killed = 0
    survivors: list[tuple[str, int, str, str]] = []
    for rel, start, end, repl, line in mutants[:cap]:
        f = root / rel
        original = f.read_bytes()
        try:
            f.write_bytes(original[:start] + repl.encode() + original[end:])
            rc, _out = run(["dune", "test", "--root", "."], root)
        finally:
            f.write_bytes(original)
        if rc == 0:
            was = original[start:end].decode("utf-8", "replace")
            survivors.append((rel, line, was, repl))
        else:
            killed += 1
    return killed, survivors
