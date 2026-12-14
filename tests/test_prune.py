"""Tests for prune — T1 anchor: "prune".

A miniature of the real use case: one CLI with flag-selected methods, a goal
output, a debug side output, a decision (pick the best match) whose result
only reaches the goal as an index, and in-place drawing into an array.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from audit_code.engines import prune

MAIN = """\
import argparse
import os
from lib import shapes, scoring, unused_mod


def render(method):
    canvas = [0] * 8
    refs = [[1, 1], [5, 5], [2, 2]]
    i = scoring.best(refs)
    debug_score = scoring.score_all(refs)
    write(os.path.join("out", "debug.txt"), debug_score)
    if method == "gap":
        shapes.draw(canvas, refs[i])
    else:
        shapes.blur(canvas)
    return canvas


def write(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(data))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", default="gap")
    a = ap.parse_args()
    os.makedirs("out", exist_ok=True)
    result = render(a.method)
    write(os.path.join("out", "goal.txt"), result)


if __name__ == "__main__":
    main()
"""

SHAPES = """\
def draw(canvas, ref):
    note = "drawing"
    for k, v in enumerate(ref):
        canvas[k] = v


def blur(canvas):
    canvas[0] = -1
"""

SCORING = """\
def best(refs):
    sums = [sum(r) for r in refs]
    return sums.index(max(sums))


def score_all(refs):
    return [r[0] * 2 for r in refs]
"""

UNUSED = """\
def never():
    return 42
"""


def _project(tmp_path: Path) -> Path:
    (tmp_path / "lib").mkdir()
    (tmp_path / "main.py").write_text(MAIN, encoding="utf-8")
    (tmp_path / "lib" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "lib" / "shapes.py").write_text(SHAPES, encoding="utf-8")
    (tmp_path / "lib" / "scoring.py").write_text(SCORING, encoding="utf-8")
    (tmp_path / "lib" / "unused_mod.py").write_text(UNUSED, encoding="utf-8")
    return tmp_path


def _report(tmp_path: Path, *extra: str) -> dict:
    root = _project(tmp_path)
    out = tmp_path / "rep.json"
    code = prune.main(
        ["-p", str(root), "--goal", "out/goal.txt", "--json", str(out), *extra, "--"]
        + [sys.executable, "main.py", "--method", "gap"]
    )
    assert code == 0
    return json.loads(out.read_text(encoding="utf-8"))


def _funcs(rep: dict) -> dict:
    return {
        (f["file"], fn["name"]): fn["status"]
        for f in rep["files"]
        for fn in f["functions"]
    }


def test_slice_keeps_goal_path_and_cuts_side_work(tmp_path):
    rep = _report(tmp_path)
    files = {f["file"]: f["status"] for f in rep["files"]}
    assert files["main.py"] == "keep"
    assert files["lib/shapes.py"] == "keep"
    assert files["lib/scoring.py"] == "keep"  # best() decides which ref is drawn
    assert files["lib/unused_mod.py"] == "keep"  # kept code imports it
    assert _funcs(rep)[("lib/unused_mod.py", "never")] == "never-ran"
    assert files["lib/__init__.py"] == "keep"  # package marker for kept code
    fns = _funcs(rep)
    assert fns[("lib/shapes.py", "draw")] == "partial"  # the `note` line is cut
    assert fns[("lib/shapes.py", "blur")] == "never-ran"  # other flag path
    assert fns[("lib/scoring.py", "best")] == "needed"
    assert fns[("lib/scoring.py", "score_all")] == "ran-unused"  # debug only
    assert fns[("main.py", "write")] == "needed"  # fh.write fills the goal


def test_io_split_goal_vs_side_output(tmp_path):
    rep = _report(tmp_path)
    assert list(rep["io"]["goals"]) == ["out/goal.txt"]
    assert "out/debug.txt" in rep["io"]["side_outputs"]


def test_render_lines_trimmed(tmp_path):
    rep = _report(tmp_path, "--lines")
    main_rows = {
        fn["name"]: fn
        for f in rep["files"]
        if f["file"] == "main.py"
        for fn in f["functions"]
    }
    cut = main_rows["render"]["cut_lines"]
    assert cut  # debug_score + its write are not on the goal path
    src = MAIN.splitlines()
    cut_text = " ".join(src[n - 1] for part in cut.split(",") for n in _expand(part))
    assert "debug_score" in cut_text
    assert "blur" in cut_text or "else" not in cut_text  # untaken branch never ran


def _expand(part: str) -> range:
    a, _, b = part.partition("-")
    return range(int(a), int(b or a) + 1)


def test_no_goal_lists_written_files(tmp_path, capsys):
    root = _project(tmp_path)
    code = prune.main(["-p", str(root), "--", sys.executable, "main.py"])
    assert code == 1
    assert "goal.txt" in capsys.readouterr().err


def test_saved_trace_reslices_without_running(tmp_path):
    root = _project(tmp_path)
    tr = tmp_path / "trace.json"
    prune.main(
        ["-p", str(root), "--goal", "out/goal.txt", "--save-trace", str(tr), "--"]
        + [sys.executable, "main.py"]
    )
    (root / "out" / "goal.txt").unlink()
    assert (
        prune.main(["-p", str(root), "--goal", "out/goal.txt", "--trace", str(tr)]) == 0
    )


def test_bad_bytes_source_still_parses(tmp_path):
    root = _project(tmp_path)
    (root / "lib" / "shapes.py").write_bytes(SHAPES.encode() + b"# caf\xe9\n")
    rep_path = tmp_path / "r.json"
    prune.main(
        ["-p", str(root), "--goal", "out/goal.txt", "--json", str(rep_path), "--"]
        + [sys.executable, "main.py"]
    )
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    assert not rep["parse_errors"]


def test_cli_smoke(tmp_path):
    root = _project(tmp_path)
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "audit_code",
            "prune",
            "-p",
            str(root),
            "--goal",
            "out/*.txt",
            "--",
            sys.executable,
            "main.py",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    assert "KEEP" in r.stdout


def test_c_writer_cv2_imwrite_is_a_goal(tmp_path):
    """cv2.imwrite writes from C (no open()); the tracer must still see it."""
    import pytest

    pytest.importorskip("cv2")
    pytest.importorskip("numpy")
    (tmp_path / "main.py").write_text(
        "import cv2\nimport numpy as np\n\n\n"
        "def make():\n    img = np.zeros((4, 4), np.uint8)\n    img[1, 1] = 255\n    return img\n\n\n"
        "cv2.imwrite('goal.png', make())\n",
        encoding="utf-8",
    )
    rep = tmp_path / "r.json"
    code = prune.main(
        ["-p", str(tmp_path), "--goal", "goal.png", "--json", str(rep), "--"]
        + [sys.executable, "main.py"]
    )
    assert code == 0
    data = json.loads(rep.read_text(encoding="utf-8"))
    assert list(data["io"]["goals"]) == ["goal.png"]


def _run_tmp(tmp_path: Path, files: dict[str, str], goal: str) -> dict:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    rep = tmp_path / "r.json"
    code = prune.main(
        ["-p", str(tmp_path), "--goal", goal, "--json", str(rep), "--"]
        + [sys.executable, "main.py"]
    )
    assert code == 0
    return json.loads(rep.read_text(encoding="utf-8"))


def test_function_named_at_module_level_is_kept(tmp_path):
    """A def whose body never runs but whose NAME a module-level table loads
    must stay, or importing the module fails (NameError)."""
    rep = _run_tmp(
        tmp_path,
        {
            "lib.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n\n\n"
            "TABLE = {'k': a}\n\n\ndef used():\n    return 'x'\n",
            "main.py": "import lib\n\nopen('goal.txt', 'w').write(lib.used())\n",
        },
        "goal.txt",
    )
    fns = _funcs(rep)
    assert fns[("lib.py", "a")] == "needed"  # loaded by TABLE at import
    assert fns[("lib.py", "b")] == "never-ran"  # nothing loads it


def test_module_imported_by_kept_code_is_kept(tmp_path):
    """`import helper` in kept code runs helper's top level; deleting the
    file would break the import even though nothing from it feeds the goal."""
    rep = _run_tmp(
        tmp_path,
        {
            "helper.py": "SCALE = 3\n\n\ndef unused():\n    return SCALE\n",
            "pkg/__init__.py": "",
            "pkg/side.py": "X = 1\n",
            "main.py": "import helper\nfrom pkg import side\n\n"
            "open('goal.txt', 'w').write('ok')\n",
        },
        "goal.txt",
    )
    files = {f["file"]: f["status"] for f in rep["files"]}
    assert files["helper.py"] == "keep"
    assert files["pkg/side.py"] == "keep"
    assert files["pkg/__init__.py"] == "keep"
    assert _funcs(rep)[("helper.py", "unused")] == "never-ran"


def test_dynamic_import_of_kept_code_is_kept(tmp_path):
    """importlib / sys.path-relative imports are seen from the recording."""
    rep = _run_tmp(
        tmp_path,
        {
            "plugins/alpha.py": "NAME = 'alpha'\n",
            "main.py": "import importlib\nimport sys\n\nsys.path.insert(0, 'plugins')\n"
            "mod = importlib.import_module('alpha')\n"
            "open('goal.txt', 'w').write('ok')\n",
        },
        "goal.txt",
    )
    files = {f["file"]: f["status"] for f in rep["files"]}
    assert files["plugins/alpha.py"] == "keep"
