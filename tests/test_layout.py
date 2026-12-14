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

# Language-neutral code: everything outside adapters/.
ENGINE_DIRS = ("cli", "core", "engines", "integrations", "reporting")

# (file relative to the package, language) — direct imports of a language.
# Python is the reference language: its six audits (wiring, phd, runtime,
# deps, quality, suite) are the core suite the runner schedules around a
# shared coverage run, and several engines reuse Python helpers. They live in
# adapters/python/ like every language; these are the engine-side callers.
# They may shrink as Python's part moves behind registry hooks; nothing new
# may be added without a reason here.
KNOWN_IMPORT_LEAKS = {
    ("engines/runner.py", "python"),  # schedules Python's six audits
    ("engines/audit_gate.py", "python"),  # G3/G4 use Python's def spans
    ("engines/callgraph.py", "python"),  # Python call graph: is_test helper
    ("engines/profiler.py", "python"),  # audit_high_counts: Python wiring/phd
    ("cli/commands/bottleneck.py", "python"),  # BOTTLE1/2 from Python phd
    ("cli/commands/profile.py", "python"),  # deadcode via Python wiring
}

# (file, extension literal) outside adapters/.
KNOWN_EXTENSION_LEAKS = {
    ("core/audit_shared.py", ".py"),  # iter_py_files: the shared discovery
    ("engines/audit_gate.py", ".py"),  # Python's G0-G4 ladder
    ("engines/profiler.py", ".py"),  # Python's AST profile walk
    ("engines/prune.py", ".py"),  # prune traces Python runs
    ("engines/prune_trace.py", ".py"),  # skips interpreter files
    ("engines/surgeon.py", ".py"),  # edits Python sources
}


def _engine_files() -> list[Path]:
    files: list[Path] = []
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
    from audit_code.engines.runner import LANGUAGE_LINTERS

    for lang in LANGUAGES:
        for tool in lang.tools:
            assert INTEGRATIONS[tool.name] is tool.module, tool.name
        auto = [(t.name, t.label) for t in lang.tools if t.auto]
        assert LANGUAGE_LINTERS.get(lang.name, []) == auto, lang.name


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


_HOOKS = (
    "gate",
    "bottleneck",
    "load_callgraph",
    "parse_backtrace",
    "profile",
    "imports",
    "def_graph",
)


def _hook_modules(lang: Language) -> set[str]:
    """Modules that define a language's engine hooks."""
    mods = set()
    for name in _HOOKS:
        hook = getattr(lang, name)
        if hook is None:
            continue
        fns = (
            [hook]
            if callable(hook) and not hasattr(hook, "__dataclass_fields__")
            else [v for v in vars(hook).values() if callable(v)]
        )
        mods |= {fn.__module__ for fn in fns}
    return mods


def test_hook_modules_load_without_tree_sitter():
    """The registry imports every hook module at startup, so a missing
    grammar must surface inside a hook (as a SKIP), never at import."""
    checked = 0
    for lang in LANGUAGES:
        for mod in _hook_modules(lang):
            assert mod.startswith(f"audit_code.adapters.{lang.name}."), mod
            path = PKG.parent / (mod.replace(".", "/") + ".py")
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                names = (
                    [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                )
                assert not any(n.startswith("tree_sitter") for n in names), mod
            checked += 1
    assert checked, "no language registers an engine hook"


def test_bottleneck_test_timing_needs_a_claiming_language(tmp_path):
    from audit_code.cli.commands.bottleneck import _bottleneck_test_timing

    assert _bottleneck_test_timing(tmp_path) is None  # no dune-project, no suite
