"""Per-language extras: declared once, and never missing in silence.

T1 anchor: "extras" — a project whose language extra is not installed is told
the exact pip command, and its partial result is a SKIP, not a PASS.
"""

import re
from pathlib import Path

import pytest

from audit_code.adapters._registry import LANGUAGES
from audit_code.core.models import AuditStatus
from audit_code.engines import audit_gate, extras
from audit_code.engines.polyglot import engine

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _declared():
    """``{extra: [requirement names]}`` of pyproject.toml."""
    text = _PYPROJECT.read_text(encoding="utf-8")
    table = text.split("[project.optional-dependencies]")[1].split("\n[")[0]
    table = re.sub(r"#.*", "", table)
    return {
        name: re.findall(r'"([A-Za-z0-9-]+(?:\[[^\]]+\])?)', body)
        for name, body in re.findall(r"(?m)^(\w+) = \[(.*?)\]$", table, re.S)
    }


def test_every_language_with_packages_has_its_extra():
    declared = _declared()
    for lang in LANGUAGES:
        if lang.packages:
            names = {r.replace("-", "_") for r in declared[lang.name]}
            assert set(lang.packages) <= names, lang.name
        assert not lang.load_ast or "tree_sitter" in lang.packages, lang.name


def test_all_covers_every_extra():
    declared = _declared()
    covered = set(re.findall(r"\w+", " ".join(declared["all"])))
    assert set(declared) - {"all", "typescript"} <= covered


def test_base_install_pulls_no_language_packages():
    text = _PYPROJECT.read_text(encoding="utf-8")
    base = text.split("dependencies = [")[1].split("]")[0]
    assert re.findall(r'"([a-z-]+)', base) == ["tomli"]


@pytest.fixture
def without_rust(monkeypatch):
    real = extras.installed
    monkeypatch.setattr(
        extras, "installed", lambda p: p != "tree_sitter_rust" and real(p)
    )


def test_the_note_gives_the_exact_command(tmp_path, capsys, without_rust):
    (tmp_path / "a.rs").write_text("fn main() {}\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("x = 1\n", encoding="utf-8")
    assert extras.missing_languages(tmp_path) == ["rust"]
    extras.warn_missing(tmp_path)
    captured = capsys.readouterr()
    assert captured.out == ""  # JSON on stdout stays valid
    assert 'pip install "audit-test[rust]"' in captured.err
    assert "tree_sitter_rust" in extras.missing_note("rust")


def test_no_note_for_languages_the_project_does_not_use(tmp_path, capsys, without_rust):
    (tmp_path / "a.go").write_text("package a\n", encoding="utf-8")
    extras.warn_missing(tmp_path)
    assert capsys.readouterr().err == ""


def test_partial_rules_finding_nothing_is_a_skip(tmp_path, monkeypatch):
    path = tmp_path / "a.rs"
    path.write_text("fn main() {}\n", encoding="utf-8")
    monkeypatch.setattr(engine, "_AST_CHECKS", {})
    monkeypatch.setattr(engine, "_AST_SKIPS", {"rust": "x not installed"})
    res = engine.run("phd", tmp_path, "rust", [path])
    assert res.status == AuditStatus.SKIP
    assert "audit-test[rust]" in res.stdout.splitlines()[0]
    path.write_text("fn f() { unsafe { g() } }\n", encoding="utf-8")
    res = engine.run("phd", tmp_path, "rust", [path])
    assert res.status != AuditStatus.SKIP  # what was found still counts


def test_python_gate_without_coverage_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_gate, "find_spec", lambda _n: None)
    verdicts: dict = {}
    audit_gate._run_g2_g3(tmp_path, {}, verdicts)
    ok, detail = verdicts["G2 suite-green"]
    assert not ok and "audit-test[python]" in detail
