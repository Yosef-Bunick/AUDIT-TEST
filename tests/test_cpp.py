"""The C/C++ adapter: rules, includes, coverage, profile.

T1 anchor: "cpp" — comments must not count as code, only internal-linkage
functions can be called dead, and includes resolve like a compiler's.
"""

import json

import pytest

from audit_code.adapters.cpp import coverage, hooks
from audit_code.adapters.cpp.cmake import CMakeBuild, project_dir
from audit_code.adapters.cpp.imports import IMPORTS
from audit_code.adapters.cpp.source import is_test_file, mask_code
from audit_code.adapters.cpp.tools import cpp_coverage
from audit_code.core.models import AuditStatus
from audit_code.engines.polyglot import engine


def _write(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _found(tmp_path, src, kind="phd", rel="a.cpp"):
    """``{rule id: [lines]}``"""
    _write(tmp_path, {rel: src})
    out: dict[str, list[int]] = {}
    for f in engine.run(kind, tmp_path, "cpp", [tmp_path / rel]).findings:
        out.setdefault(f.rule_id, []).append(f.line)
    return out


def test_mask_keeps_offsets_digit_separators_and_raw_strings():
    src = "int n = 1'000'000; auto s = R\"x(a \" b)x\"; char q = '\"'; f(); // g"
    masked = mask_code(src)
    assert len(masked) == len(src)
    assert "1'000'000" in masked and "f();" in masked
    assert 'a " b' not in masked and "g" not in masked


def test_comments_and_strings_are_not_findings(tmp_path):
    src = '// never call strcpy(a, b)\nconst char *s = "gets(x)";\n/* system("x") */\n'
    assert _found(tmp_path, src) == {}


def test_catch_all_that_rethrows_is_fine(tmp_path):
    found = _found(
        tmp_path,
        "void f() {\n  try { a(); } catch (...) { throw; }\n"
        "  try { a(); } catch (...) { log(); }\n"
        "  try { a(); } catch (...) { p = std::current_exception(); }\n}\n",
    )
    assert found["poly-catch-all"] == [3]


def test_dead_static_and_anonymous_functions(tmp_path):
    src = (
        "static void dead_static() {}\nnamespace { void dead_anon() {} }\n"
        "static int used() { return 1; }\nint api() { return used(); }\n"
    )
    assert _found(tmp_path, src, "wiring") == {"poly-wiring-dead": [1, 2]}


def test_header_statics_are_not_called_dead(tmp_path):
    src = "static inline int helper(int x) { return x; }\n"
    assert _found(tmp_path, src, "wiring", "a.h") == {}


def test_process_launching(tmp_path):
    found = _found(
        tmp_path,
        'void f(S& o) {\n  std::system("ls");\n  execv("a", b);\n  o.system("x");\n}\n',
    )
    assert found["cpp-ast-shell-call"] == [2, 3]


def test_sql_lock_order_and_empty_tests(tmp_path):
    guard = "std::lock_guard<std::mutex>"
    found = _found(
        tmp_path,
        f"void a() {{ {guard} x(m1); {guard} y(m2); }}\n"
        f"void b() {{ {guard} x(m2); {guard} y(m1); }}\n"
        'void q(D& d, S s) { d.query("SELECT * FROM t WHERE x=" + s); }\n'
        'void r(D& d) { d.query("SELECT 1"); }\n'
        "TEST(A, B) { foo(); }\nTEST(A, C) { EXPECT_EQ(1, foo()); }\n",
    )
    assert found["cpp-ast-sql-concat"] == [3]
    assert "cpp-ast-lock-order" in found
    assert found["cpp-ast-test-no-assert"] == [5]


def test_static_init_order(tmp_path):
    src = "int g = init();\nconstexpr int c = f(1);\nauto l = [] { return f(); };\n"
    assert _found(tmp_path, src)["cpp-ast-global-init-call"] == [1]
    # an unexpanded macro can make a local look global
    assert "cpp-ast-global-init-call" not in _found(tmp_path, src + "MACRO:: }} (\n")


def test_hxx_files_are_scanned(tmp_path):
    _write(tmp_path, {"a.hxx": "int f();\n"})
    assert [p.name for p in engine.detect(tmp_path)["cpp"]] == ["a.hxx"]


def test_includes_resolve_beside_then_include_dir(tmp_path):
    _write(
        tmp_path,
        {
            "include/api.h": "",
            "src/local.h": "",
            "src/main.cpp": '#include "api.h"\n#include "local.h"\n'
            '#include <vector>\n// #include "gone.h"\n',
            "lib/deep/x/only.h": "",
            "src/b.cpp": '#include "x/only.h"\n',
        },
    )

    def edges(rel):
        found = IMPORTS.resolve(tmp_path / rel, tmp_path, set(), {})
        return {str(f).replace("\\", "/").rsplit("/", 1)[-1] for f in found}

    assert edges("src/main.cpp") == {"api.h", "local.h"}
    assert edges("src/b.cpp") == {"only.h"}


@pytest.mark.parametrize(
    "rel, expected",
    [("tests/a.cpp", True), ("src/core_test.cc", True), ("src/contest.cpp", False)],
)
def test_test_files(rel, expected):
    assert is_test_file(rel) is expected


# ── cmake, coverage ──


def test_project_dir_is_the_outermost_cmakelists(tmp_path):
    _write(tmp_path, {"p/CMakeLists.txt": "", "p/src/CMakeLists.txt": "", "b.c": ""})
    assert project_dir(tmp_path, "p/src/a.cpp") == tmp_path / "p"
    assert project_dir(tmp_path, "b.c") is None


def test_an_empty_ctest_suite_is_not_a_pass(tmp_path):
    seen = []

    def run(cmd, cwd, timeout, env):
        seen.append(cmd)
        return (8, "No tests were found!!!") if "ctest" in cmd[0] else (0, "")

    failed = CMakeBuild(tmp_path, tmp_path / "b", run, 5).prove()
    assert "no tests" in failed and "--no-tests=error" in seen[-1]


def _gcov(root, file, lines):
    entry = {
        "file": file,
        "lines": [{"line_number": n, "count": c} for n, c in lines.items()],
    }
    return json.dumps({"current_working_directory": str(root), "files": [entry]})


def test_gcov_json_merges_objects_and_drops_system_headers(tmp_path):
    out = "\n".join(
        [
            _gcov(tmp_path, "src/a.cpp", {1: 0, 2: 4}),
            _gcov(tmp_path, "src/a.cpp", {1: 1, 2: 0}),
            _gcov(tmp_path, "/usr/include/vector", {1: 1}),
            "some warning",
        ]
    )
    assert coverage.parse_gcov(out, tmp_path) == {"src/a.cpp": {1: 1, 2: 4}}


def _fake_toolchain(root, compiler_id, report):
    """cmake, ctest and gcov as far as `collect` can tell."""

    def run(cmd, cwd, timeout, env):
        if "-B" in cmd:
            assert "--coverage" in env["CXXFLAGS"]
            info = "CMakeFiles/4.0/CMakeCXXCompiler.cmake"
            text = f'set(CMAKE_CXX_COMPILER "/x/g++")\nset(CMAKE_CXX_COMPILER_ID "{compiler_id}")\n'
            _write(root / "build" / "0", {info: text, "a.cpp.gcno": ""})
        return 0, report if "gcov" in cmd[0] else ""

    return run


def test_collect_needs_gcc(tmp_path, monkeypatch):
    monkeypatch.setattr(coverage, "which", lambda name: name)
    report = _gcov(tmp_path, "a.cpp", {1: 1})

    def collect(compiler_id):
        run = _fake_toolchain(tmp_path, compiler_id, report)
        return coverage.collect(tmp_path, [tmp_path], tmp_path / "build", run)

    assert collect("GNU") == ({"a.cpp": {1: 1}}, "")
    cov, why = collect("MSVC")
    assert cov is None and "MSVC" in why


def test_cpp_coverage_skips_without_cmake(tmp_path, monkeypatch):
    monkeypatch.setattr(coverage, "which", lambda _n: None)
    res = cpp_coverage.run(tmp_path)
    assert res.status == AuditStatus.SKIP and res.tool_missing


def test_coverage_functions_leave_gtest_cases_out():
    src = b"int f() {\n  return 1;\n}\nvoid e() {}\nTEST(A, B) { f(); }\nint d();\n"
    assert coverage.function_spans(src) == [("f", 1, 3)]


# ── profile ──


def test_profile_counts(tmp_path):
    src = (
        '#include <vector>\n#include "my/util.h"\n'
        "class P { void hid(); public: void go(); int n; };\n"
        "struct Q { void open(); };\n"
        "static int priv() { return 1; }\n"
        "namespace a { int api(int x, int y = 2) { for (;;) { cv::blur(x); } } }\n"
    )
    _write(tmp_path, {"a.cpp": src})

    def read(path, encoding):
        return path.read_text(encoding=encoding)

    [(_text, tally)] = hooks.profile(
        tmp_path, [tmp_path / "a.cpp"], "utf-8", frozenset({"cv"}), read
    )
    assert tally["functions"] == 2 and tally["loops"] == 1
    assert tally["imports"] == {"vector", "my/util"} and tally["compute_ops"] == 1
    assert tally["modules"] == {"P": ["go"], "Q": ["open"]}
    assert [(p["name"], p["args"]) for p in tally["public"]] == [("api", 2)]
