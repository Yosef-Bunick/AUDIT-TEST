"""The gate for Rust and C/C++, and the engines every language's gate shares.

T1 anchor: "gate" — what cannot run is never a pass, unrun changed code fails
G3, and surviving mutants fail G4.
"""

import argparse
import shutil
import subprocess
import sys

import pytest

from audit_code.adapters._language import GateContext
from audit_code.adapters.cpp import coverage as cpp_coverage
from audit_code.adapters.cpp import gate as cpp_gate
from audit_code.adapters.rust import cargo
from audit_code.adapters.rust import coverage as rust_coverage
from audit_code.adapters.rust import gate as rust_gate
from audit_code.engines import audit_gate, lang_gate, line_coverage, mutation
from audit_code.engines.mutation import Mutant

_RUST = "pub fn price(q: i32, u: i32) -> i32 {\n    if q >= 10 && u > 0 {\n        q * u - 5\n    } else {\n        0\n    }\n}\n"
_CPP = (
    "int price(int q, int u) {\n    if (q >= 10 && u > 0) {\n"
    "        return q * u - 5;\n    }\n    return 0;\n}\n"
)


def _ctx(root, run=None):
    return GateContext(root=root, run=run or audit_gate._run, suite_timeout=300)


def _args(**kw):
    return argparse.Namespace(**{"no_static": True, "fast": False, "kill": 60, **kw})


# ── coverage ──


def test_lcov_and_cobertura_agree(tmp_path):
    (tmp_path / "a.x").write_text("", encoding="utf-8")
    lcov = f"SF:{tmp_path / 'a.x'}\nDA:1,2\nDA:3,0\nend_of_record\nSF:/no/b.x\nDA:1,1\n"
    xml = '<class filename="a.x"><line number="1" hits="2"/><line hits="0" number="3"/>'
    expected = {"a.x": {1: 2, 3: 0}}
    assert line_coverage.parse_lcov(lcov, tmp_path) == expected
    assert line_coverage.parse_cobertura(xml) == expected


def test_uncovered_tells_dead_absent_and_unmeasured_apart(tmp_path):
    (tmp_path / "a.x").write_text("", encoding="utf-8")
    (tmp_path / "b.x").write_text("", encoding="utf-8")

    def spans(_src):
        return [("dead", 1, 3), ("ran", 4, 6), ("template", 7, 9)]

    cov = {"a.x": {2: 0, 5: 1}}
    changed = {"a.x": {2, 5, 8}, "b.x": None}
    missed = line_coverage.uncovered(tmp_path, cov, changed, spans)
    assert missed.functions == [("a.x", 1, "dead")] and missed.lines == {"a.x": [2]}
    assert missed.absent == ["b.x"]
    assert missed.unmeasured == [("a.x", 7, "template")]
    assert lang_gate.execution("X", "t", missed)[0] is False
    assert "template" in lang_gate.unmeasured_note(missed)[0]


def test_only_unmeasured_code_is_named_not_passed_silently():
    missed = line_coverage.Uncovered(unmeasured=[("a.x", 7, "template")])
    assert lang_gate.execution("X", "t", missed)[0] is True
    assert lang_gate.unmeasured_note(missed)


# ── mutation ──


def _mutants(functions, src, lines):
    src = src.encode()
    bodies = [f.child_by_field_name("body") for f in functions(src)]
    return mutation.find_mutants("a", src, bodies, lines)


@pytest.mark.parametrize(
    "functions, src",
    [
        (rust_coverage.production_functions, _RUST),
        (cpp_coverage.production_functions, _CPP),
    ],
)
def test_mutants_sit_on_changed_lines_only(functions, src):
    assert [(m.old, m.new) for m in _mutants(functions, src, {2})] == [
        (">=", "<"),
        ("10", "11"),
        ("&&", "||"),
        (">", "<="),
    ]
    assert _mutants(functions, src, {4}) == []


def test_sample_spreads_over_the_change():
    mutants = [Mutant("a", i, i, i + 1, "x", "y") for i in range(100)]
    assert [m.line for m in mutation.sample(mutants, 4)] == [0, 25, 50, 75]
    assert mutation.sample(mutants[:3], 4) == mutants[:3]


def test_run_mutants_judges_and_restores(tmp_path):
    file = tmp_path / "a"
    file.write_bytes(b"a<b<c")
    mutants = [Mutant("a", 1, 1, 2, "<", ">"), Mutant("a", 1, 3, 4, "<", ">")]

    def suite():
        return 1 if file.read_bytes() == b"a>b<c" else 0

    result = mutation.run_mutants(tmp_path, mutants, lambda: True, suite, 60)
    assert result.passed is False and len(result.survivors) == 1
    assert "1/2" in result.detail
    result = mutation.run_mutants(tmp_path, mutants, lambda: False, suite, 60)
    assert result.passed is None  # nothing compiled: no verdict either way
    assert file.read_bytes() == b"a<b<c"


# ── fail-closed ──


def test_a_suite_that_cannot_run_fails(tmp_path, monkeypatch):
    ok, detail = rust_gate._suite([], ["a.rs"], _ctx(tmp_path))
    assert not ok and "Cargo.toml" in detail
    monkeypatch.setattr(rust_gate, "which", lambda _n: None)
    ok, detail = rust_gate._suite([tmp_path], [], _ctx(tmp_path))
    assert not ok and "cargo not installed" in detail
    (ok, detail), builds = cpp_gate._suite(tmp_path, ["a.cpp"], _ctx(tmp_path))
    assert not ok and "CMakeLists.txt" in detail and builds == []
    (tmp_path / "CMakeLists.txt").write_text("", encoding="utf-8")
    monkeypatch.setattr(cpp_gate, "which", lambda _n: None)
    (ok, detail), _ = cpp_gate._suite(tmp_path, ["a.cpp"], _ctx(tmp_path))
    assert not ok and "cmake not installed" in detail


def test_syntax_gates(tmp_path):
    (tmp_path / "a.rs").write_text("fn f( {}\n", encoding="utf-8")
    (tmp_path / "a.cpp").write_text("int x = ;\n", encoding="utf-8")
    assert rust_gate._syntax(["a.rs"], _ctx(tmp_path))[0] is False
    assert cpp_gate._syntax(["a.cpp"], _ctx(tmp_path))[0] is False
    # macros can defeat the grammar: with a build, the compiler decides
    (tmp_path / "CMakeLists.txt").write_text("", encoding="utf-8")
    ok, detail = cpp_gate._syntax(["a.cpp"], _ctx(tmp_path))
    assert ok and "left to the compiler" in detail


def test_build_output_is_not_a_change(tmp_path):
    assert rust_gate._is_source(tmp_path, "src/lib.rs")
    assert not rust_gate._is_source(tmp_path, "target/debug/build/x/out.rs")
    assert not cpp_gate._is_source(tmp_path, "build/CMakeFiles/x.cpp")


def test_rust_run_names_what_it_could_not_prove(tmp_path, monkeypatch):
    shadow = tmp_path / "shadow"
    (shadow / "src").mkdir(parents=True)
    (shadow / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    (shadow / "src/lib.rs").write_text(_RUST, encoding="utf-8")
    monkeypatch.setattr(rust_gate, "which", lambda name: name)
    monkeypatch.setattr(cargo, "which", lambda name: name)
    monkeypatch.setattr(rust_coverage, "which", lambda _n: None)
    ctx = _ctx(tmp_path, lambda *a, **k: (0, ""))  # a suite that never fails
    verdicts, unproven = rust_gate._run(
        shadow, {"src/lib.rs": {2}}, _args(), "HIGH", ctx
    )
    assert verdicts["G2 cargo-test"][0] is True
    assert "G3 rust-execution" not in verdicts
    assert "cargo-llvm-cov" in unproven[0]
    assert verdicts["G4 rust-mutation"] == (False, "0/4 mutants killed (0%)")


def test_a_red_suite_stops_before_coverage(tmp_path, monkeypatch):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    (shadow / "CMakeLists.txt").write_text("", encoding="utf-8")
    (shadow / "a.cpp").write_text(_CPP, encoding="utf-8")
    monkeypatch.setattr(cpp_gate, "which", lambda name: name)
    ctx = _ctx(tmp_path, lambda *a, **k: (2, "a.cpp:1: error: no"))
    verdicts, unproven = cpp_gate._run(shadow, {"a.cpp": {2}}, _args(), None, ctx)
    ok, detail = verdicts["G2 ctest"]
    assert not ok and "error: no" in detail
    assert not any(k.startswith(("G3", "G4")) for k in verdicts)
    assert "G3/G4" in unproven[0]


# ── with a real toolchain ──


def _gate(repo):
    return subprocess.run(
        [sys.executable, "-m", "audit_code", "gate", "-p", str(repo)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )


def _commit(repo):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    git += ["-c", "commit.gpgsign=false"]
    for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "init"]):
        subprocess.run([*git, *cmd], cwd=repo, check=True, capture_output=True)


@pytest.mark.skipif(not shutil.which("cargo"), reason="cargo not installed")
def test_rust_gate_end_to_end(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / ".gitignore").write_text("target\n", encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    lib = tmp_path / "src/lib.rs"
    lib.write_text("", encoding="utf-8")
    _commit(tmp_path)

    def tests(*asserts):
        body = "".join(f"        {a}\n" for a in asserts)
        lib.write_text(
            f"{_RUST}#[cfg(test)]\nmod tests {{\n    #[test]\n    fn t() {{\n{body}"
            "    }\n}\n",
            encoding="utf-8",
        )

    tests("assert!(super::price(10, 2) != 0);")
    weak = _gate(tmp_path)
    assert weak.returncode == 1 and "[FAIL] G4 rust-mutation" in weak.stdout
    covered = shutil.which("cargo-llvm-cov") is not None
    if covered:  # the else branch never ran
        assert "src/lib.rs: 1 changed line(s) never run [5]" in weak.stdout
    else:
        assert "G3 execution proof (cargo-llvm-cov not installed" in weak.stdout
    tests(
        "assert_eq!(super::price(10, 2), 15);",
        "assert_eq!(super::price(9, 2), 0);",
        "assert_eq!(super::price(10, 0), 0);",
    )
    strong = _gate(tmp_path)
    assert strong.returncode == 0, strong.stdout
    assert "[PASS] G4 rust-mutation" in strong.stdout
    assert ("[PASS] G3 rust-execution" in strong.stdout) is covered


def _cmake_works(tmp_path):
    """cmake is no use without a compiler it can find."""
    if not shutil.which("cmake") or not shutil.which("ctest"):
        return False
    probe = tmp_path / "probe"
    probe.mkdir()
    (probe / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\nproject(p CXX)\n", encoding="utf-8"
    )
    cmd = ["cmake", "-S", str(probe), "-B", str(probe / "b")]
    return subprocess.run(cmd, capture_output=True, timeout=300).returncode == 0


def test_cpp_gate_end_to_end(tmp_path):
    if not _cmake_works(tmp_path):
        pytest.skip("no working cmake + C++ compiler")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\nproject(demo CXX)\nenable_testing()\n"
        "add_executable(t t_test.cpp core.cpp)\nadd_test(NAME t COMMAND t)\n",
        encoding="utf-8",
    )
    (repo / "core.cpp").write_text("", encoding="utf-8")
    test = repo / "t_test.cpp"
    test.write_text("int main() { return 0; }\n", encoding="utf-8")
    _commit(repo)
    (repo / "core.cpp").write_text(_CPP, encoding="utf-8")
    weak = _gate(repo)
    assert weak.returncode == 1 and "[FAIL] G4 cpp-mutation" in weak.stdout
    test.write_text(
        "int price(int, int);\nint main() {\n  return !(price(10, 2) == 15 && "
        "price(9, 2) == 0 && price(10, 0) == 0);\n}\n",
        encoding="utf-8",
    )
    strong = _gate(repo)
    assert strong.returncode == 0, strong.stdout
    assert "[PASS] G4 cpp-mutation" in strong.stdout
