"""Layout rules: engines reach languages only through the registry.

T1 anchors: "_registry", "_language", "types"

Language names and extensions come from ``adapters/_registry.py``, so a new
language is covered without editing this file. ``KNOWN_*`` lists the leaks
that still exist while the restructure is in progress; they may only shrink.
A new leak fails, and so does a listed one that has been fixed (delete it).
"""

import ast
import re
from pathlib import Path

import pytest

from audit_code.adapters import ALL
from audit_code.adapters._language import Language
from audit_code.adapters._registry import LANGUAGES
from audit_code.engines.polyglot import types

PKG = Path(__file__).resolve().parent.parent / "src" / "audit_code"
NAMES = {lang.name for lang in LANGUAGES}

# Language-neutral code: new packages plus the flat modules that become
# engines in later phases.
ENGINE_DIRS = ("cli", "engines")
FLAT_ENGINES = (
    "audit_gate",
    "callgraph",
    "defgraph",
    "gate",
    "graph",
    "phd",
    "profiler",
    "prune",
    "quality",
    "runner",
    "runtime",
    "suite",
    "wiring",
)

# (file relative to the package, language) — direct imports of a language.
KNOWN_IMPORT_LEAKS = {
    ("audit_gate.py", "ocaml"),  # phase 6: gate hooks
    ("callgraph.py", "ocaml"),  # phase 6: call-graph loader hook
    ("cli/commands/bottleneck.py", "ocaml"),  # phase 6: bottleneck hook
    ("profiler.py", "ocaml"),  # phase 6: profile hook
    ("graph.py", "ocaml"),  # phase 7: OCaml import parser -> adapters/ocaml
}

# (file, extension literal) inside cli/ and engines/.
KNOWN_EXTENSION_LEAKS = {
    ("cli/commands/bottleneck.py", ".py"),  # phase 6: _has_python -> registry
}


def _engine_files() -> list[Path]:
    files = [PKG / f"{m}.py" for m in FLAT_ENGINES if (PKG / f"{m}.py").exists()]
    for d in ENGINE_DIRS:
        files += sorted((PKG / d).rglob("*.py"))
    return files


def _rel(p: Path) -> str:
    return p.relative_to(PKG).as_posix()


def _imported_languages(tree: ast.AST) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
            if node.module == "audit_code.adapters":
                mods += [f"audit_code.adapters.{a.name}" for a in node.names]
        elif isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        for mod in mods:
            parts = mod.split(".")
            if parts[:2] == ["audit_code", "adapters"] and len(parts) > 2:
                if parts[2] in NAMES:
                    found.add(parts[2])
    return found


def _extension_pattern() -> re.Pattern:
    exts = {e for lang in LANGUAGES if lang.adapter for e in lang.adapter.extensions}
    alts = "|".join(sorted((re.escape(e) for e in exts), key=len, reverse=True))
    return re.compile(rf"^\*?({alts})$")


def _scan() -> tuple[set, set]:
    ext_re = _extension_pattern()
    imports, exts = set(), set()
    for f in _engine_files():
        tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
        rel = _rel(f)
        imports |= {(rel, lang) for lang in _imported_languages(tree)}
        if rel.split("/")[0] not in ENGINE_DIRS:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                m = ext_re.match(node.value)
                if m:
                    exts.add((rel, m.group(1)))
    return imports, exts


@pytest.fixture(scope="module")
def scan():
    return _scan()


def test_no_new_language_imports_in_engines(scan):
    new = scan[0] - KNOWN_IMPORT_LEAKS
    assert not new, f"engine code imports a language directly: {sorted(new)}"


def test_known_import_leaks_are_still_real(scan):
    fixed = KNOWN_IMPORT_LEAKS - scan[0]
    assert not fixed, f"fixed — remove from KNOWN_IMPORT_LEAKS: {sorted(fixed)}"


def test_no_new_extension_literals_in_engines(scan):
    new = scan[1] - KNOWN_EXTENSION_LEAKS
    assert not new, f"engine code names a language extension: {sorted(new)}"


def test_known_extension_leaks_are_still_real(scan):
    fixed = KNOWN_EXTENSION_LEAKS - scan[1]
    assert not fixed, f"fixed — remove from KNOWN_EXTENSION_LEAKS: {sorted(fixed)}"


def test_registry_names_are_unique_and_match_folders():
    names = [lang.name for lang in LANGUAGES]
    assert len(names) == len(set(names))
    for name in names:
        assert (PKG / "adapters" / name).is_dir(), name


def test_registry_covers_every_adapter_folder():
    folders = {
        p.name
        for p in (PKG / "adapters").iterdir()
        if p.is_dir() and (p / "adapter.py").exists()
    }
    assert folders == {lang.name for lang in LANGUAGES if lang.adapter}


def test_all_adapters_follow_registry_order():
    assert [a.language for a in ALL] == [
        lang.name for lang in LANGUAGES if lang.adapter
    ]


def test_language_rejects_mismatched_adapter():
    with pytest.raises(ValueError):
        Language("go", ALL[0])


def test_rule_types_build_from_strings():
    r = types.rule("x-1", types.Severity.HIGH, "msg", r"foo", unless_file=r"bar")
    assert r.pattern.search("a foo") and r.unless_file.search("bar")
    d = types.defp(r"def (?P<name>\w+)", public=r"^pub")
    assert d.regex.match("def go").group("name") == "go"
    assert types.defp(r"x").public is None


def test_language_tools_reach_integrations_and_runner():
    from audit_code.integrations import INTEGRATIONS
    from audit_code.runner import LANGUAGE_LINTERS

    for lang in LANGUAGES:
        for tool in lang.tools:
            assert INTEGRATIONS[tool.name] is tool.module, tool.name
        if lang.tools:
            assert LANGUAGE_LINTERS[lang.name] == [
                (t.name, t.label) for t in lang.tools
            ]


def test_language_tools_live_in_their_language_folder():
    names = []
    for lang in LANGUAGES:
        for tool in lang.tools:
            assert tool.module.__name__.startswith(
                f"audit_code.adapters.{lang.name}.tools."
            ), tool.module.__name__
            assert hasattr(tool.module, "run"), tool.name
            names.append(tool.name)
    assert len(names) == len(set(names)), "a tool name is registered twice"
