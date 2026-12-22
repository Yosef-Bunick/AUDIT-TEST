"""Tests for audit_gate — the per-change G0–G4 verdict.

The mutation engine (_mutation_sites / _apply_mutation) is verified for each bug
class, and g4_mutation is run END-TO-END: it injects real bugs into a fixture
module and the fixture's tests must kill them. The git-worktree orchestration
(main / _run_gates) is left to a separate integration fixture.
"""

import ast
import subprocess
import sys

from audit_code.engines import audit_gate as gate
from audit_code.engines import lang_gate
from audit_code.adapters._language import GateContext
from audit_code.adapters.ocaml import gate as ocaml_gate

# ── mutation engine: each bug class is found and applied ──


def _first(code, kind):
    tree = ast.parse(code)
    nodes = [n for k, n in gate._mutation_sites(tree, None) if k == kind]
    return tree, nodes


def test_mutation_swaps_comparison():
    tree, nodes = _first("y = a < b\n", "cmp")
    assert nodes
    gate._apply_mutation("cmp", nodes[0])
    assert ">=" in ast.unparse(tree)


def test_mutation_swaps_boolean_operator():
    tree, nodes = _first("y = a and b\n", "bool")
    assert nodes
    gate._apply_mutation("bool", nodes[0])
    assert " or " in ast.unparse(tree)


def test_mutation_swaps_arithmetic():
    tree, nodes = _first("y = a + b\n", "arith")
    assert nodes
    gate._apply_mutation("arith", nodes[0])
    assert "a - b" in ast.unparse(tree)


def test_mutation_flips_boolean_literal():
    tree, nodes = _first("y = True\n", "flip")
    assert nodes
    gate._apply_mutation("flip", nodes[0])
    assert "False" in ast.unparse(tree)


def test_mutation_offbyone_on_int_literal():
    tree, nodes = _first("y = 5\n", "offby1")
    assert nodes
    gate._apply_mutation("offby1", nodes[0])
    assert "6" in ast.unparse(tree)


def test_mutation_sites_respects_changed_lines():
    # Only line 2 is "changed"; the compare on line 1 must be ignored.
    code = "a = x < 1\nb = y > 2\n"
    tree = ast.parse(code)
    sites = gate._mutation_sites(tree, {2})
    assert all(node.lineno == 2 for _kind, node in sites)


# ── helpers ──


def test_changed_defs_selects_touched_def(tmp_path):
    (tmp_path / "m.py").write_text(
        "def foo():\n    a = 1\n    b = 2\n    return a + b\n", encoding="utf-8"
    )
    defs = gate._changed_defs(tmp_path, {"m.py": None})
    assert any(qual.endswith("foo") for _rel, qual, *_rest in defs)


def test_tests_referencing_finds_module(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_m.py").write_text("import m\n", encoding="utf-8")
    assert gate._tests_referencing(tmp_path, "m")


# ── G4 end-to-end: real bug injection, tests must kill it ──


def test_g4_mutation_kills_detectable_bugs(tmp_path):
    shadow = tmp_path / "shadow"
    (shadow / "tests").mkdir(parents=True)
    (shadow / "calc.py").write_text(
        "def is_big(n):\n    return n > 10\n", encoding="utf-8"
    )
    # Boundary-covering tests: kill both the comparison swap AND the 10->11
    # off-by-one. `python -m pytest` runs with cwd=shadow, so `import calc` works.
    (shadow / "tests" / "test_calc.py").write_text(
        "from calc import is_big\n"
        "def test_boundaries():\n"
        "    assert is_big(20) is True\n"
        "    assert is_big(11) is True\n"
        "    assert is_big(10) is False\n"
        "    assert is_big(5) is False\n",
        encoding="utf-8",
    )
    changed = {"calc.py": {2}}
    defs = [("calc.py", "is_big", 1, 2, 2)]  # rel, qual, defline, body_start, body_end
    res = gate.g4_mutation(shadow, changed, defs, kill_pct=60)
    assert res[0] is not None, res  # sites existed
    ok, detail, _survivors = res
    assert ok is True, detail
    assert "killed" in detail


def test_g4_mutation_neutral_when_no_sites(tmp_path):
    shadow = tmp_path / "shadow"
    (shadow / "tests").mkdir(parents=True)
    # A body with no mutable logic — only a string return.
    (shadow / "m.py").write_text("def label():\n    return 'hello'\n", encoding="utf-8")
    res = gate.g4_mutation(shadow, {"m.py": {2}}, [("m.py", "label", 1, 2, 2)], 60)
    assert res[0] is None  # nothing to prove → neutral, not a failure


# ── OCaml ladder: G0 tree-sitter syntax, G1 portable rules, G2 dune test ──


def _ctx(root, run=None):
    return GateContext(root=root, run=run or gate._run, suite_timeout=60)


def test_ocaml_syntax_gate(tmp_path):
    ctx = _ctx(tmp_path)
    (tmp_path / "ok.ml").write_text("let x = 1\n", encoding="utf-8")
    (tmp_path / "bad.ml").write_text("let x = (1 +\n", encoding="utf-8")
    (tmp_path / "t.cppo.ml").write_text(
        "#ifdef X\nlet y = 2\n#endif\n", encoding="utf-8"
    )
    assert ocaml_gate._ocaml_syntax(["ok.ml", "t.cppo.ml"], ctx)[0] is True
    ok, detail = ocaml_gate._ocaml_syntax(["ok.ml", "bad.ml"], ctx)
    assert ok is False and detail.startswith("bad.ml:1")


def test_ocaml_static_counts_respect_severity(tmp_path):
    (tmp_path / "a.ml").write_text(
        "let f x = Obj.magic x\nlet g l = List.hd l\n", encoding="utf-8"
    )
    high = lang_gate.static_counts(tmp_path, "ocaml", "HIGH")
    medium = lang_gate.static_counts(tmp_path, "ocaml", "MEDIUM")
    assert high["ocaml-phd"] == 1  # Obj.magic only
    assert medium["ocaml-phd"] >= 2  # + List.hd


def test_dune_test_is_fail_closed(tmp_path, monkeypatch):
    assert ocaml_gate._dune_test(tmp_path, _ctx(tmp_path))[0] is False  # no dune
    (tmp_path / "dune-project").write_text("(lang dune 3.0)\n", encoding="utf-8")
    monkeypatch.setattr(ocaml_gate.shutil, "which", lambda _n: None)
    ok, detail = ocaml_gate._dune_test(tmp_path, _ctx(tmp_path))
    assert ok is False and "not installed" in detail
    monkeypatch.setattr(ocaml_gate.shutil, "which", lambda _n: "dune")
    seen = []

    def fake_run(cmd, cwd, timeout=300, env=None):
        seen.append(cmd)
        return (0 if len(seen) == 1 else 1), ""

    ctx = _ctx(tmp_path, fake_run)
    assert ocaml_gate._dune_test(tmp_path, ctx) == (True, "dune test passed")
    assert seen[0][:2] == ["dune", "test"]
    assert ocaml_gate._dune_test(tmp_path, ctx)[0] is False


def test_ocaml_gates_flag_new_high(tmp_path, monkeypatch):
    shadow, head = tmp_path / "shadow", tmp_path / "head_ocaml"
    for d, body in ((shadow, "let f x = Obj.magic x\n"), (head, "let f x = x\n")):
        d.mkdir()
        (d / "a.ml").write_text(body, encoding="utf-8")
    monkeypatch.setattr(lang_gate.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(
        ocaml_gate, "_dune_test", lambda s, c: (True, "dune test passed")
    )

    class Args:
        no_static = False
        fast = True
        kill = 60

    v, unproven = ocaml_gate._run_ocaml_gates(
        shadow, {"a.ml": None}, Args, "HIGH", _ctx(tmp_path, lambda *a, **k: (0, ""))
    )
    assert v["G1 ocaml-static"] == (False, "ocaml-phd: 0->1")
    assert v["G2 dune-test"][0] is True
    # no dune / bisect here: G3 is named as unproven, never passed
    assert "G3 ocaml-execution" not in v
    assert unproven and unproven[0].startswith("G3 execution proof")


def test_ocaml_g3_flags_changed_code_never_run(tmp_path):
    (tmp_path / "lib.ml").write_text(
        "let used x =\n  x + 1\nlet unused y =\n  y - 1\n", encoding="utf-8"
    )
    cov = {"lib.ml": {2: 5, 4: 0}}
    ok, detail = ocaml_gate._ocaml_g3(tmp_path, {"lib.ml": {2}}, cov)
    assert ok is True
    ok, detail = ocaml_gate._ocaml_g3(tmp_path, {"lib.ml": {2, 4}}, cov)
    assert ok is False and "lib.ml:3 unused" in detail and "[4]" in detail
    ok, detail = ocaml_gate._ocaml_g3(tmp_path, {"lib.ml": None}, {})
    assert ok is False and "absent from coverage" in detail


def test_ocaml_gate_ignores_dune_build_output(tmp_path):
    """Found by a live dune run: an un-ignored _build/ showed up as changed,
    so G0 parsed dune's binary .pp.ml copies and G3 chased build copies."""
    assert ocaml_gate._is_ml_source(tmp_path, "lib/calc.ml")
    assert ocaml_gate._is_ml_source(tmp_path, "lib/calc.mli")
    assert not ocaml_gate._is_ml_source(tmp_path, "_build/default/lib/calc.pp.ml")
    assert not ocaml_gate._is_ml_source(
        tmp_path, "_build/install/default/lib/calc/calc.ml"
    )
    assert not ocaml_gate._is_ml_source(tmp_path, "_opam/lib/foo/foo.ml")
    assert not ocaml_gate._is_ml_source(tmp_path, "lib/calc.py")


def test_python_gate_works_outside_this_repository(tmp_path):
    """G1 ran the audit scripts from inside the judged project, which only
    this repository has, so every other Python project failed it."""
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    git += ["-c", "commit.gpgsign=false"]
    (tmp_path / "tests").mkdir()
    calc, main = tmp_path / "calc.py", tmp_path / "main.py"
    test = tmp_path / "tests" / "test_main.py"
    calc.write_text("def one():\n    return 1\n", encoding="utf-8")
    main.write_text("import calc\n\nTOTAL = calc.one()\nprint(TOTAL)\n", "utf-8")
    header = (
        "import sys\nfrom pathlib import Path\n\n"
        "sys.path.insert(0, str(Path(__file__).parents[1]))\nimport main\n\n\n"
        "def test_total():\n    assert main.TOTAL == "
    )
    test.write_text(f"{header}1\n", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "i"]):
        subprocess.run([*git, *cmd], cwd=tmp_path, check=True, capture_output=True)

    with calc.open("a", encoding="utf-8") as fh:
        fh.write("\n\ndef add(a, b):\n    total = a + b\n    return total\n")
    text = main.read_text("utf-8").replace("one()", "add(calc.one(), 2)")
    main.write_text(text, "utf-8")
    test.write_text(f"{header}3\n", encoding="utf-8")
    res = subprocess.run(
        [sys.executable, "-m", "audit_code", "gate", "fast", "-p", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert "[PASS] G1 static-regression" in res.stdout, res.stdout
    assert res.returncode == 0, res.stdout

    with calc.open("a", encoding="utf-8") as fh:
        fh.write("\n\ndef run(x):\n    return eval(x)\n")
    high, completed = gate._static_high(tmp_path, "HIGH")["audit_phd"]
    assert completed and high == 1
