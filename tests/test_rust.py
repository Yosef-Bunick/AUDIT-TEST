"""The Rust adapter: rules, imports, coverage, profile, bottle, Cargo.lock.

T1 anchor: "rust" — tests must not count as findings, comments must not count
as code, and `use` paths must resolve through the crate layout.
"""

import pytest

from audit_code.adapters.rust import cargo, coverage, hooks
from audit_code.adapters.rust.crates import CrateIndex
from audit_code.adapters.rust.imports import IMPORTS
from audit_code.adapters.rust.source import lines_in_tests, mask_code
from audit_code.adapters.rust.tools import cargo_osv, rust_coverage
from audit_code.adapters.rust.uses import use_map
from audit_code.core import osv
from audit_code.core.models import AuditStatus, Severity
from audit_code.engines.polyglot import engine


def _write(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _found(tmp_path, src, kind="phd", rel="src/a.rs"):
    """``{rule id: [lines]}``"""
    _write(tmp_path, {rel: src})
    out: dict[str, list[int]] = {}
    for f in engine.run(kind, tmp_path, "rust", [tmp_path / rel]).findings:
        out.setdefault(f.rule_id, []).append(f.line)
    return out


# ── what is code, what is a test ──


def test_mask_keeps_offsets_and_knows_lifetimes_and_raw_strings():
    src = "fn f<'a>(x: &'a str) { r#\"a \" b\"#; '\"'; /* x /* y */ z */ g() } // h"
    masked = mask_code(src)
    assert len(masked) == len(src)
    assert "fn f<'a>(x: &'a str)" in masked and "g()" in masked
    assert not any(word in masked for word in ('a " b', "x /*", "z", "h"))


def test_comments_strings_and_tests_are_not_findings(tmp_path):
    found = _found(
        tmp_path,
        "// call x.unwrap() here\n"
        'fn f() { let s = "panic!(now) unsafe { }"; use_it(s); }\n'
        "#[cfg(test)]\nmod tests {\n    #[test]\n"
        "    fn t() { g().unwrap(); panic!(); assert!(true); }\n}\n",
    )
    assert found == {}


def test_lines_in_tests_covers_attributes_and_nested_modules():
    src = "fn a() {}\n#[test]\n#[ignore]\nfn t() {\n}\nfn b() {}\n"
    assert lines_in_tests(src) == {2, 3, 4, 5}
    assert lines_in_tests("#[tokio::test]\nasync fn t() {}\n") == {1, 2}
    assert lines_in_tests("#[cfg(not(test))]\nfn a() {}\n") == set()


# ── wiring ──


def test_dead_functions_generic_ones_included(tmp_path):
    found = _found(
        tmp_path,
        "fn dead() {}\nfn generic_dead<T: Copy>(t: T) {}\n/// calls lonely()\n"
        "fn lonely() {}\nfn main() { used(); }\nfn used() {}\n",
        "wiring",
        "src/main.rs",
    )
    assert found == {"poly-wiring-dead": [1, 2, 4]}


@pytest.mark.parametrize(
    "src",
    [
        "#[test]\nfn t() { assert!(true); }\n",
        "#[no_mangle]\nfn exported() {}\n",
        '#[get("/")]\nfn route() {}\n',
        "#[tokio::main]\nasync fn entry() {}\n",
        "#[allow(dead_code)]\nfn kept() {}\n",
        "struct A;\nimpl std::fmt::Display for A { fn fmt(&self) {} }\n",
        "trait T { fn needed(&self); fn dflt(&self) {} }\n",
        '#[serde(default = "port")]\nstruct S;\nfn port() -> u8 { 1 }\n',
    ],
)
def test_functions_called_by_something_else_are_not_dead(tmp_path, src):
    assert _found(tmp_path, src, "wiring") == {}


def test_a_source_dir_named_target_or_bin_is_scanned(tmp_path):
    _write(
        tmp_path,
        {
            "Cargo.toml": '[package]\nname = "x"\n',
            "src/target/parser.rs": "fn a() {}\n",
            "src/bin/tool.rs": "fn main() {}\n",
            "target/debug/build.rs": "fn b() {}\n",
        },
    )
    names = [
        p.relative_to(tmp_path).as_posix() for p in engine.detect(tmp_path)["rust"]
    ]
    assert sorted(names) == ["src/bin/tool.rs", "src/target/parser.rs"]


# ── rules ──


def test_empty_error_arms_only(tmp_path):
    found = _found(
        tmp_path,
        "fn f() {\n"
        "    match x() { Ok(v) => v, Err(_) => {} }\n"
        "    match x() { Ok(v) => v, Err(_) => () }\n"
        "    if let Err(_) = x() { /* nothing */ }\n"
        "    match y() { Some(v) => g(v), None => {} }\n"
        "    if let Err(e) = x() { log(e) }\n"
        "}\n",
    )
    assert found == {"rs-ast-empty-err": [2, 3, 4]}


def test_commands_graded_by_who_picks_the_program(tmp_path):
    _write(
        tmp_path,
        {
            "a.rs": "fn f(p: &str) {\n"
            '    std::process::Command::new("sh");\n'
            "    Command::new(p);\n"
            '    Command::new("ls");\n'
            "}\n"
        },
    )
    res = engine.run("phd", tmp_path, "rust", [tmp_path / "a.rs"])
    graded = {f.line: f.severity for f in res.findings if f.rule_id == "rs-ast-command"}
    assert graded == {2: Severity.HIGH, 3: Severity.MEDIUM, 4: Severity.INFO}


def test_async_rules(tmp_path):
    found = _found(
        tmp_path,
        "use std::fs;\n"
        "async fn a(v: Vec<u8>) {\n"
        '    fs::read("x");\n'
        "    for i in v { h(i).await; }\n"
        '    tokio::fs::read("x").await;\n'
        '    tokio::task::spawn_blocking(|| std::fs::read("y"));\n'
        "}\n"
        'fn sync() { fs::read("x"); }\n',
    )
    assert found["rs-ast-blocking-in-async"] == [3]
    assert found["rs-ast-await-in-loop"] == [4]


def test_sql_built_with_format(tmp_path):
    found = _found(
        tmp_path,
        "fn s(c: &C) {\n"
        '    c.execute(&format!("SELECT * FROM t WHERE a={}", x), []);\n'
        '    c.execute("SELECT 1", []);\n}\n',
    )
    assert found["rs-ast-sql-format"] == [2]


def test_locks_taken_in_opposite_order(tmp_path):
    a, b = "let a = self.a.lock().ok();", "let b = self.b.lock().ok();"
    both = f"fn x(&self) {{ {a} {b} }}\nfn y(&self) {{ {b} {a} }}\n"
    assert "rs-ast-lock-order" in _found(tmp_path, f"impl S {{ {both} }}")
    same = f"fn x(&self) {{ {a} {b} }}\nfn y(&self) {{ {a} {b} c(); }}\n"
    assert "rs-ast-lock-order" not in _found(tmp_path, f"impl S {{ {same} }}")


def test_duplicate_bodies(tmp_path):
    body = (
        "{\n    let mut t = 0;\n    for i in v {\n        t += i * 2;\n    }\n"
        "    if t > 9 {\n        t = 9;\n    }\n    log(t, v.len());\n    t + 1\n}"
    )
    found = _found(tmp_path, f"fn a(v: V) -> i32 {body}\nfn b(v: V) -> i32 {body}\n")
    assert found.get("rs-ast-duplicate-fn")


def test_a_test_that_asserts_nothing(tmp_path):
    found = _found(
        tmp_path,
        "#[test]\nfn bare() { f(); }\n"
        "#[test]\nfn asserts() { assert_eq!(f(), 1); }\n"
        "#[test]\n#[should_panic]\nfn panics() { f(); }\n"
        "#[test]\nfn custom() { snapshot!(f()); }\n",
    )
    assert list(found) == ["rs-ast-test-no-assert"]
    assert len(found["rs-ast-test-no-assert"]) == 1


# ── imports ──


def test_use_map_expands_groups_aliases_and_self():
    names = use_map("use a::{b, c::{self, d as e}};\nuse std::fmt;")
    assert names["b"] == ("a", "b") and names["c"] == ("a", "c")
    assert names["e"] == ("a", "c", "d") and names["fmt"] == ("std", "fmt")


def test_imports_resolve_crate_super_and_mod(tmp_path):
    _write(
        tmp_path,
        {
            "Cargo.toml": '[package]\nname = "my-app"\n',
            "src/main.rs": "mod util;\nmod engine;\nuse crate::engine::core::Widget;\n",
            "src/util.rs": "// use crate::engine::core;\n",
            "src/engine/mod.rs": "pub mod core;\npub mod sib;\n",
            "src/engine/core.rs": "use super::sib::go;\n",
            "src/engine/sib.rs": "pub fn go() {}\n",
            "tests/it.rs": "use my_app::util;\n",
        },
    )
    state: dict = {}

    def edges(rel):
        found = IMPORTS.resolve(tmp_path / rel, tmp_path, set(), state)
        return {str(f).replace("\\", "/").rsplit("src/", 1)[-1] for f in found}

    assert edges("src/main.rs") == {"util.rs", "engine/mod.rs", "engine/core.rs"}
    assert edges("src/engine/core.rs") == {"engine/sib.rs"}
    assert edges("src/util.rs") == set()


def test_crate_index_finds_modules_by_path(tmp_path):
    _write(
        tmp_path,
        {
            "Cargo.toml": '[package]\nname = "x"\n',
            "src/lib.rs": "mod a;\n",
            "src/a/mod.rs": "mod b;\n",
            "src/a/b.rs": "",
        },
    )
    index = CrateIndex(tmp_path)
    lib = index.files[(tmp_path / "src/lib.rs").resolve()]
    assert index.module(lib, ("a", "b")).path.name == "b.rs"
    assert index.module(lib, ("nope",)) is None


# ── cargo, coverage ──


def test_project_dir_prefers_the_workspace(tmp_path):
    _write(
        tmp_path,
        {
            "ws/Cargo.toml": '[workspace]\nmembers = ["m"]\n',
            "ws/m/Cargo.toml": '[package]\nname = "m"\n',
            "ws/m/src/lib.rs": "",
            "loose.rs": "",
        },
    )
    dirs, loose = cargo.project_dirs(tmp_path, ["ws/m/src/lib.rs", "loose.rs"])
    assert dirs == [tmp_path / "ws"] and loose == ["loose.rs"]


def test_coverage_functions_leave_tests_out(tmp_path):
    src = (
        b"pub fn a() -> i32 {\n    1\n}\nfn empty() {}\n"
        b"#[cfg(test)]\nmod tests {\n    #[test]\n    fn t() { a(); }\n}\n"
    )
    assert coverage.function_spans(src) == [("a", 1, 3)]
    _write(tmp_path, {"src/lib.rs": src.decode(), "tests/it.rs": "fn t() {}\n"})
    changed = {"src/lib.rs": {2, 8}, "tests/it.rs": {1}, "gone.rs": None}
    assert coverage.production_lines(tmp_path, changed) == {"src/lib.rs": {2}}


def _fake_llvm_cov(report):
    def run(cmd, cwd, timeout, env):
        with open(cmd[cmd.index("--output-path") + 1], "w", encoding="utf-8") as fh:
            fh.write(report)
        return 0, ""

    return run


def test_coverage_reads_llvm_cov_and_drops_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(coverage, "which", lambda name: name)
    _write(tmp_path, {"src/lib.rs": ""})
    report = (
        f"SF:{tmp_path / 'src' / 'lib.rs'}\nDA:1,3\nDA:2,0\nend_of_record\n"
        "SF:/elsewhere/dep.rs\nDA:1,1\nend_of_record\n"
    )
    cov, why = coverage.collect(tmp_path, [tmp_path], _fake_llvm_cov(report))
    assert (cov, why) == ({"src/lib.rs": {1: 3, 2: 0}}, "")
    cov, why = coverage.collect(tmp_path, [tmp_path], lambda *a: (101, "boom"))
    assert cov is None and "boom" in why


def test_rust_coverage_skips_without_the_tool_and_flags_unrun(tmp_path, monkeypatch):
    monkeypatch.setattr(coverage, "which", lambda _n: None)
    _write(
        tmp_path,
        {"Cargo.toml": "", "src/lib.rs": "pub fn a() { x(); }\npub fn b() { y(); }\n"},
    )
    res = rust_coverage.run(tmp_path)
    assert res.status == AuditStatus.SKIP and "cargo-llvm-cov" in res.stdout
    monkeypatch.setattr(coverage, "which", lambda name: name)
    report = f"SF:{tmp_path / 'src' / 'lib.rs'}\nDA:1,3\nDA:2,0\nend_of_record\n"
    monkeypatch.setattr(rust_coverage, "_run", _fake_llvm_cov(report))
    res = rust_coverage.run(tmp_path)
    assert [(f.line, f.severity) for f in res.findings] == [(2, Severity.MEDIUM)]


# ── Cargo.lock ──

_LOCK = (
    'version = 4\n\n[[package]]\nname = "time"\nversion = "0.1.42"\n'
    'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
    'dependencies = [\n "libc",\n]\n\n'
    '[[package]]\nname = "mine"\nversion = "0.1.0"\n'
)


def test_cargo_osv_reads_registry_packages_only(tmp_path):
    assert cargo_osv.run(tmp_path).status == AuditStatus.SKIP
    _write(tmp_path, {"app/Cargo.lock": _LOCK, "target/x/Cargo.lock": _LOCK})
    pins = cargo_osv.locked_packages(tmp_path)
    assert pins == {("time", "0.1.42"): "app/Cargo.lock"}


@pytest.mark.parametrize(
    "ids, kind, severity",
    [
        (["RUSTSEC-1"], "unmaintained", Severity.INFO),
        (["RUSTSEC-1"], "unsound", Severity.MEDIUM),
        (["RUSTSEC-1"], None, Severity.HIGH),
        (["GHSA-1", "RUSTSEC-1"], "unmaintained", Severity.HIGH),
    ],
)
def test_cargo_osv_grades_notices(tmp_path, monkeypatch, ids, kind, severity):
    _write(tmp_path, {"Cargo.lock": _LOCK})
    monkeypatch.delenv("AUDIT_NO_NETWORK", raising=False)
    monkeypatch.setattr(cargo_osv, "query_osv", lambda pins, timeout: [ids])
    record = {"affected": [{"database_specific": {"informational": kind}}]}
    monkeypatch.setattr(osv, "advisory", lambda _id: record)
    res = cargo_osv.run(tmp_path)
    assert [f.severity for f in res.findings] == [severity]
    failed = severity == Severity.HIGH
    assert res.status == (AuditStatus.FAIL if failed else AuditStatus.WARN)


def test_cargo_osv_unknown_advisory_stays_high(tmp_path, monkeypatch):
    def down(_id):
        raise OSError("offline")

    _write(tmp_path, {"Cargo.lock": _LOCK})
    monkeypatch.delenv("AUDIT_NO_NETWORK", raising=False)
    monkeypatch.setattr(cargo_osv, "query_osv", lambda pins, timeout: [["RUSTSEC-1"]])
    monkeypatch.setattr(osv, "advisory", down)
    assert cargo_osv.run(tmp_path).findings[0].severity == Severity.HIGH


# ── bottle, profile ──


def test_bottle_static_checks(tmp_path):
    src = "async fn a(v: V) {\n for i in v { h(i).await; }\n std::fs::read(p);\n}\n"
    _write(tmp_path, {"a.rs": src})
    found = hooks.BOTTLENECK.static(tmp_path, [tmp_path / "a.rs"])
    assert [f["line"] for f in found["BOTTLE1"]] == [2]
    assert [f["line"] for f in found["BOTTLE2"]] == [3]


def test_cargo_test_times_slowest_first():
    out = (
        "     Running unittests src/lib.rs (target/debug/deps/a-1)\n"
        "test result: ok. 1 passed; finished in 0.30s\n"
        "     Running tests/it.rs (target/debug/deps/it-1)\n"
        "test result: FAILED. 1 failed; finished in 1.25s\n"
        "   Doc-tests demo\n"
        "test result: ok. 0 passed; finished in 0.00s\n"
    )
    timed = [(t["command"], t["sec"]) for t in hooks.parse_test_times(out)]
    assert timed == [
        ("tests/it.rs", 1.25),
        ("unittests src/lib.rs", 0.3),
        ("doc-tests demo", 0.0),
    ]


def test_bottle_timing_needs_a_cargo_project(tmp_path, monkeypatch):
    assert hooks.BOTTLENECK.test_timing(tmp_path) is None
    _write(tmp_path, {"Cargo.toml": ""})
    monkeypatch.setattr(hooks, "which", lambda _n: None)
    timing, note = hooks.BOTTLENECK.test_timing(tmp_path)
    assert timing is None and "cargo not installed" in note


def test_profile_counts(tmp_path):
    src = (
        "use rayon::prelude::*;\nuse crate::x;\npub struct P;\n"
        "impl P { pub fn go(&self) {} fn hid(&self) {} }\n"
        "pub fn api(a: i32, b: i32) { for i in 0..a { rayon::join(f, g); } }\n"
        "pub(crate) fn inner() {}\n"
    )
    _write(tmp_path, {"a.rs": src})

    def read(path, encoding):
        return path.read_text(encoding=encoding)

    files = [tmp_path / "a.rs"]
    [(text, tally)] = hooks.profile(
        tmp_path, files, "utf-8", frozenset({"rayon"}), read
    )
    assert text == src
    assert tally["functions"] == 4 and tally["loops"] == 1
    assert tally["imports"] == {"rayon"} and tally["compute_ops"] == 1
    assert tally["modules"] == {"P": ["go"]}
    assert [(p["name"], p["args"]) for p in tally["public"]] == [("api", 2)]
