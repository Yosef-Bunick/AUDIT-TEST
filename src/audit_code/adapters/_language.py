"""The interface every language implements, so engines can treat them alike.

A language lives in ``adapters/<name>/`` and is listed once in
``adapters/_registry.py``. Engines (``engines/``, ``cli/``) reach a language
only through its :class:`Language` record, never by importing
``audit_code.adapters.<name>`` directly; ``tests/test_layout.py`` enforces it.

Hooks are added here when an engine starts calling them (polyglot spec, AST
checks, import parsing, call-graph loading, gate steps, profiling). A hook a
language does not support is ``None``.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from audit_code.adapters.base import LanguageAdapter
from audit_code.engines.polyglot.types import LangSpec

# (passed, detail) — one gate's verdict line.
Verdict = tuple[bool, str]


@dataclass(frozen=True)
class GateContext:
    """What the gate engine lends a language's gate steps.

    ``root`` is the repository being judged; ``run(cmd, cwd, timeout, env)``
    returns ``(returncode, output)``; ``suite_timeout`` bounds a test run.
    """

    root: Path
    run: Callable[..., tuple[int, str]]
    suite_timeout: int


@dataclass(frozen=True)
class GateSteps:
    """A language's rungs of the gate ladder; the engine keeps the verdict.

    ``is_source(root, rel)`` picks the changed files this language judges.
    ``syntax(changed, ctx)`` is G0. ``run(shadow, changed, args, severity, ctx)``
    runs the remaining gates and returns ``(verdicts, unproven)``, where
    ``unproven`` names what could not be checked — never counted as a pass.
    """

    label: str
    is_source: Callable[[Path, str], bool]
    syntax: Callable[[list[str], GateContext], Verdict]
    run: Callable[
        [Path, dict, Any, str | None, GateContext], tuple[dict[str, Verdict], list]
    ]


@dataclass(frozen=True)
class BottleneckSteps:
    """A language's part of ``bottle``.

    ``static(target, files)`` returns ``{"BOTTLE1": [...], "BOTTLE2": [...]}``
    items. ``test_timing(target)`` returns ``(data, note)`` for ``bottle
    tests``, or ``None`` when the project has no suite of this language.
    """

    static: Callable[[Path, list[Path]], dict[str, list[dict]]]
    test_timing: Callable[[Path], tuple[dict | None, str] | None]
    timing_title: str


@dataclass(frozen=True)
class ImportSteps:
    """A language's part of the import graph (``audit-test graph <file>``).

    ``resolve(path, root, skip, state)`` returns the absolute paths of the
    project files *path* imports; ``state`` is a dict kept per language for
    one graph build (an index, a cache). ``dialects`` are ``(extension,
    name)`` pairs that count as their own language when edges between
    languages are found (``.ts`` is ``typescript``). ``cross_patterns`` are
    ``(regex, edge_type, target_hint)`` subprocess/FFI calls written in this
    language; the engine tries them on every file.
    """

    extensions: tuple[str, ...]
    resolve: Callable[[Path, Path, set[str], dict], Iterable[str]]
    dialects: tuple[tuple[str, str], ...] = ()
    cross_patterns: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class DefGraphSteps:
    """A language's part of the def graph (``graph <file> --def``):
    ``build(path, text)`` returns ``{def: {called defs}}``, or ``None``."""

    extensions: tuple[str, ...]
    build: Callable[[Path, str], dict[str, set[str]] | None]


@dataclass(frozen=True)
class Tool:
    """An external tool run as an audit module when its language is detected.

    ``name`` is the module name users select (``--skip``, ``[audit]``) and must
    stay stable; ``module`` exposes ``run(target_root) -> AuditResult``.
    ``auto`` tools run whenever their language is detected; the others run
    only when selected by name.
    """

    name: str
    label: str
    module: ModuleType
    auto: bool = True


@dataclass(frozen=True)
class Language:
    """One supported language and the hooks engines call for it.

    ``spec`` feeds the polyglot engine; ``aliases`` are other names that select
    the same language (``typescript``); ``load_ast`` imports the language's
    tree-sitter rule pack on demand and returns its ``run(root, files)``;
    ``tools`` are the external tools run when the language is detected.

    ``gate`` and ``bottleneck`` are the language's steps in those commands.
    ``load_callgraph`` imports, on demand, ``load(graph, files, Node, Mod)``
    that adds the language's definitions to a call graph. ``parse_backtrace``
    reads the language's runtime backtrace into ``(file, line, func)`` frames,
    outermost first. ``profile(root, files, encoding, heavy_libs, read)``
    returns one ``(text, stats)`` per profiled file, ``None`` for a file it
    had to skip. ``imports`` and ``def_graph`` are the language's parts of
    ``audit-test graph``. ``packages`` are the import names of what the
    language's pip extra installs (``audit-test[<name>]`` in pyproject.toml).
    """

    name: str
    adapter: type[LanguageAdapter] | None = None
    spec: LangSpec | None = None
    aliases: tuple[str, ...] = ()
    load_ast: Callable[[], Callable] | None = None
    tools: tuple[Tool, ...] = ()
    gate: GateSteps | None = None
    bottleneck: BottleneckSteps | None = None
    load_callgraph: Callable[[], Callable] | None = None
    parse_backtrace: Callable[[str], list[tuple[str, int, str]]] | None = None
    profile: Callable[..., list[tuple[str, dict] | None]] | None = None
    imports: ImportSteps | None = None
    def_graph: DefGraphSteps | None = None
    packages: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for kind, got in (
            ("adapter", self.adapter and self.adapter.language),
            ("spec", self.spec and self.spec.language),
        ):
            if got and got != self.name:
                raise ValueError(
                    f"Language {self.name!r} registered with {kind} for {got!r}"
                )
