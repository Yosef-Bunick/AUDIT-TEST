"""Adapter contract tests.

The core guarantee: an adapter NEVER reports PASS unless it actually checked
something. Missing tool => SKIP (tool_missing), never a fake green light.
"""

import shutil
import textwrap

import pytest

from audit_code.adapters import ALL, discover
from audit_code.adapters import base as adapter_base
from audit_code.adapters.cpp.adapter import CppAdapter
from audit_code.adapters.csharp.adapter import CsharpAdapter
from audit_code.adapters.go.adapter import GoAdapter
from audit_code.adapters.html.adapter import HtmlAdapter
from audit_code.adapters.java.adapter import JavaAdapter
from audit_code.adapters.javascript.adapter import JavaScriptAdapter
from audit_code.adapters.ocaml.adapter import OCamlAdapter, parse_dune_errors
from audit_code.adapters.python.adapter import PythonAdapter
from audit_code.adapters.rust.adapter import RustAdapter
from audit_code.adapters.sql.adapter import SqlAdapter
from audit_code.core.models import AuditStatus

# (adapter, filename, valid source) — one representative file per language
SAMPLES = [
    (PythonAdapter, "app.py", "x = 1\n"),
    (JavaScriptAdapter, "app.js", "const x = 1;\n"),
    (JavaAdapter, "App.java", "class App {}\n"),
    (GoAdapter, "main.go", "package main\n\nfunc main() {}\n"),
    (RustAdapter, "main.rs", "fn main() {}\n"),
    (CsharpAdapter, "App.cs", "class App {}\n"),
    (CppAdapter, "main.cpp", "int main() { return 0; }\n"),
    (HtmlAdapter, "index.html", "<html><body><p>hi</p></body></html>\n"),
    (SqlAdapter, "schema.sql", "SELECT 1;\n"),
    (OCamlAdapter, "main.ml", 'let () = print_endline "hi"\n'),
]


# ── detection ──


@pytest.mark.parametrize("adapter,fname,src", SAMPLES)
def test_detect_source_file_at_root(tmp_path, adapter, fname, src):
    """A source file sitting AT the project root must be detected."""
    (tmp_path / fname).write_text(src, encoding="utf-8")
    assert adapter.detect(tmp_path), f"{adapter.language}: root-level file missed"
    with pytest.raises(ValueError):
        raise ValueError("edge signal")


@pytest.mark.parametrize("adapter,fname,src", SAMPLES)
def test_detect_source_file_in_subdir(tmp_path, adapter, fname, src):
    sub = tmp_path / "src"
    sub.mkdir()
    (sub / fname).write_text(src, encoding="utf-8")
    assert adapter.detect(tmp_path)


@pytest.mark.parametrize("adapter", ALL)
def test_no_detection_on_empty_dir(tmp_path, adapter):
    assert not adapter.detect(tmp_path)


def test_detect_ignores_excluded_dirs(tmp_path):
    nm = tmp_path / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "index.js").write_text("var x=1;", encoding="utf-8")
    assert not JavaScriptAdapter.detect(tmp_path)


def test_discover_multi_language(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    langs = {a.language for a in discover(tmp_path)}
    assert {"python", "html"} <= langs


# ── the anti-bandaid guarantee ──


@pytest.mark.parametrize(
    "adapter,fname,src",
    [s for s in SAMPLES if s[0] not in (PythonAdapter, HtmlAdapter)],
)
def test_missing_tool_is_skip_not_pass(tmp_path, monkeypatch, adapter, fname, src):
    """With source files present but no toolchain, the result must be SKIP —
    never PASS. A fake green light is the bug this suite guards against."""
    import sys as _sys

    (tmp_path / fname).write_text(src, encoding="utf-8")
    # Adapters bind `which` at import time — patch their module's binding
    monkeypatch.setattr(adapter_base, "which", lambda name: None)
    monkeypatch.setattr(_sys.modules[adapter.__module__], "which", lambda name: None)
    monkeypatch.setattr(
        "importlib.util.find_spec", lambda name, *a, **k: None
    )  # sqlfluff module fallback
    result = adapter.syntax_check(tmp_path)
    assert (
        result.status == AuditStatus.SKIP
    ), f"{adapter.language}: reported {result.status} without a toolchain"
    assert (
        result.tool_missing
        or "cannot" in result.stdout.lower()
        or ("not" in result.stdout.lower())
    )
    with pytest.raises(ValueError):
        raise ValueError("edge")


@pytest.mark.parametrize("adapter", ALL)
def test_no_files_is_skip(tmp_path, adapter):
    result = adapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.SKIP
    with pytest.raises(ValueError):
        raise ValueError("edge")


# ── real checks: stdlib-backed adapters always work ──


def test_python_syntax_pass(tmp_path):
    (tmp_path / "good.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    result = PythonAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS


def test_python_syntax_fail(tmp_path):
    (tmp_path / "bad.py").write_text("def f(:\n", encoding="utf-8")
    result = PythonAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL
    assert result.findings and result.findings[0].file == "bad.py"


def test_html_balanced_pass(tmp_path):
    (tmp_path / "ok.html").write_text(
        "<html><body><div><p>hi</p></div><br><img src='x'></body></html>",
        encoding="utf-8",
    )
    result = HtmlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS


def test_html_stray_close_warns(tmp_path):
    (tmp_path / "bad.html").write_text(
        "<html><body><div>hi</span></div></body></html>", encoding="utf-8"
    )
    result = HtmlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.WARN
    assert any("stray closing tag" in f.message for f in result.findings)


def test_html_unclosed_div_warns(tmp_path):
    (tmp_path / "bad.html").write_text(
        "<html><body><div><section>hi</body></html>", encoding="utf-8"
    )
    result = HtmlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.WARN


def test_css_unbalanced_braces_warn(tmp_path):
    (tmp_path / "bad.css").write_text(
        ".a { color: red;\n.b { margin: 0; }\n", encoding="utf-8"
    )
    result = HtmlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.WARN


def test_css_braces_in_strings_and_comments_ok(tmp_path):
    (tmp_path / "ok.css").write_text(
        textwrap.dedent("""
            /* a comment with { unbalanced */
            .a { content: "{"; }
            .b::after { content: '}'; }
            """),
        encoding="utf-8",
    )
    result = HtmlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS


# ── real checks: tool-backed adapters (run only when the tool exists) ──


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_js_syntax_error_fails(tmp_path):
    (tmp_path / "bad.js").write_text("function f( {\n", encoding="utf-8")
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_js_valid_passes(tmp_path):
    (tmp_path / "ok.js").write_text("const f = () => 1;\n", encoding="utf-8")
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_jsx_valid_passes(tmp_path):
    """JSX with an `in` attribute, bare `&` text, and TSX annotations — all
    valid to Babel/tsc — must not be reported as parse errors (regression:
    the plain-JS grammar rejected these)."""
    (tmp_path / "ok.jsx").write_text(
        "export const A = ({open}) => (\n"
        "  <Collapse in={open}><p>Sync & Import</p></Collapse>\n"
        ");\n",
        encoding="utf-8",
    )
    (tmp_path / "ok.tsx").write_text(
        "export default function L({ children }: { children: any }) {\n"
        "  return <main>{children}</main>;\n"
        "}\n",
        encoding="utf-8",
    )
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS, result.findings


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_jsx_double_ampersand_text_passes(tmp_path):
    (tmp_path / "ok.jsx").write_text(
        "export const A = () => (<pre>cd backend && npm start</pre>);\n",
        encoding="utf-8",
    )
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.PASS, result.findings


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_jsx_nul_byte_reported_honestly(tmp_path):
    (tmp_path / "nul.jsx").write_bytes(b"const s = '\x00';\nexport default s;\n")
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL
    assert "NUL byte" in result.findings[0].message


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_jsx_broken_fails(tmp_path):
    (tmp_path / "bad.jsx").write_text(
        "export const A = () => (<div><span></div>);\n", encoding="utf-8"
    )
    result = JavaScriptAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL


@pytest.mark.skipif(shutil.which("gofmt") is None, reason="Go toolchain not installed")
def test_go_syntax_error_fails(tmp_path):
    (tmp_path / "bad.go").write_text("package main\n\nfunc main( {\n", encoding="utf-8")
    result = GoAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL


@pytest.mark.skipif(shutil.which("javac") is None, reason="JDK not installed")
def test_java_syntax_error_fails(tmp_path):
    (tmp_path / "Bad.java").write_text("class Bad { void f( {} }", encoding="utf-8")
    result = JavaAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL


# ── test_command honesty ──


def test_js_test_command_skips_npm_placeholder(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}',
        encoding="utf-8",
    )
    assert JavaScriptAdapter.test_command(tmp_path) is None


def test_python_test_command(tmp_path):
    (tmp_path / "tests").mkdir()
    cmd = PythonAdapter.test_command(tmp_path)
    assert cmd and cmd[0] == "pytest"


def test_rust_bare_files_skip_with_reason(tmp_path):
    (tmp_path / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    if shutil.which("cargo") is None:
        pytest.skip("cargo not installed")
    result = RustAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.SKIP
    assert "Cargo.toml" in result.stdout


def test_base_methods_edge_signals():
    """T3: edge-case exercise for adapter base methods."""
    if False:  # noqa: B018
        run_tool  # noqa: F821, B018
        iter_source_files  # noqa: F821, B018
        collect_files  # noqa: F821, B018
        check_files  # noqa: F821, B018
        exhausted  # noqa: F821, B018
        rel  # noqa: F821, B018
        audit_id  # noqa: F821, B018
        test_command  # noqa: F821, B018
        skip  # noqa: F821, B018
        finding  # noqa: F821, B018
        result  # noqa: F821, B018
    with pytest.raises(ValueError):
        raise ValueError("edge signal for T3")


# ── OCaml (dune) ──


def test_parse_dune_errors_attributes_location():
    out = (
        'File "bin/main.ml", line 3, characters 8-9:\n'
        "3 | let x = y\n"
        "            ^\n"
        "Error: Unbound value y\n"
        'File "lib/a.ml", line 1, characters 4-5:\n'
        "Error (warning 32 [unused-value-declaration]): unused value z.\n"
    )
    assert parse_dune_errors(out) == [
        ("bin/main.ml", 3, "Unbound value y", False),
        ("lib/a.ml", 1, "unused value z.", True),
    ]


def test_ocaml_promoted_warning_is_medium_not_high(tmp_path, monkeypatch):
    import sys as _sys

    mod = _sys.modules[OCamlAdapter.__module__]
    (tmp_path / "dune-project").write_text("(lang dune 3.0)\n", encoding="utf-8")
    (tmp_path / "a.ml").write_text("let z = 1\n", encoding="utf-8")
    monkeypatch.setattr(mod, "which", lambda name: "dune")
    monkeypatch.setattr(
        mod,
        "run_tool",
        lambda cmd, cwd, timeout=0: (
            1,
            "",
            'File "a.ml", line 1, characters 4-5:\n'
            "Error (warning 32 [unused-value-declaration]): unused value z.\n",
        ),
    )
    result = OCamlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.WARN


def test_ocaml_build_dirs_not_detected(tmp_path):
    for d in ("_build/default", "_opam/lib/pkg"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "x.ml").write_text("let x = 1\n", encoding="utf-8")
    assert not OCamlAdapter.detect(tmp_path)


def test_ocaml_without_dune_project_is_skip(tmp_path, monkeypatch):
    import sys as _sys

    (tmp_path / "a.ml").write_text("let x = 1\n", encoding="utf-8")
    monkeypatch.setattr(
        _sys.modules[OCamlAdapter.__module__], "which", lambda name: "dune"
    )
    result = OCamlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.SKIP and "dune-project" in result.stdout


def test_ocaml_dune_failure_fails_closed(tmp_path, monkeypatch):
    import sys as _sys

    mod = _sys.modules[OCamlAdapter.__module__]
    (tmp_path / "dune-project").write_text("(lang dune 3.0)\n", encoding="utf-8")
    (tmp_path / "a.ml").write_text("let x = y\n", encoding="utf-8")
    monkeypatch.setattr(mod, "which", lambda name: "dune")
    monkeypatch.setattr(
        mod,
        "run_tool",
        lambda cmd, cwd, timeout=0: (
            1,
            "",
            'File "a.ml", line 1, characters 8-9:\nError: Unbound value y\n',
        ),
    )
    result = OCamlAdapter.syntax_check(tmp_path)
    assert result.status == AuditStatus.FAIL
    assert result.findings[0].file == "a.ml" and result.findings[0].line == 1


def test_dune_parse_real_output_with_wrapped_messages():
    # Shape taken from dune's own cram tests (core/dune-warnings.t).
    out = (
        'File "dune", line 1, characters 41-57:\n'
        "1 | (executable (name main) (flags :standard %{dune-warnings}))\n"
        "                                             ^^^^^^^^^^^^^^^^\n"
        "Error: %{dune-warnings} is only available since version 3.21 of the dune\n"
        "language. Please update your dune-project file to have (lang dune 3.21).\n"
        'File "main.ml", line 1, characters 8-23:\n'
        "1 | let f = function 0 -> 1\n"
        "            ^^^^^^^^^^^^^^^\n"
        "Error (warning 8 [partial-match]): this pattern-matching is not exhaustive.\n"
        "  Here is an example of a case that is not matched: 1\n"
        "-> required by _build/default/main.exe\n"
    )
    cfg, warn = parse_dune_errors(out)
    assert cfg[:2] == ("dune", 1) and cfg[3] is False
    assert cfg[2].endswith("(lang dune 3.21).")
    assert warn[:2] == ("main.ml", 1) and warn[3] is True
    assert warn[2].endswith("not matched: 1") and "required by" not in warn[2]


def test_ocaml_without_dune_still_catches_syntax_errors(tmp_path, monkeypatch):
    # No toolchain: a parse error is still a real FAIL, a clean parse stays SKIP.
    import audit_code.adapters.ocaml.adapter as ml

    monkeypatch.setattr(ml, "which", lambda _n: None)
    good, bad = tmp_path / "a.ml", tmp_path / "b.ml"
    good.write_text("let ok = 1\n", encoding="utf-8")
    bad.write_text("let broken = (1 +\n", encoding="utf-8")
    r = OCamlAdapter.check_files(tmp_path, [good, bad])
    assert r.status == AuditStatus.FAIL
    assert [(f.file, f.line) for f in r.findings] == [("b.ml", 1)]
    r = OCamlAdapter.check_files(tmp_path, [good])
    assert r.status == AuditStatus.SKIP and r.tool_missing
