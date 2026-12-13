"""The interface every language implements, so engines can treat them alike.

A language lives in ``adapters/<name>/`` and is listed once in
``adapters/_registry.py``. Engines (``engines/``, ``cli/``) reach a language
only through its :class:`Language` record, never by importing
``audit_code.adapters.<name>`` directly; ``tests/test_layout.py`` enforces it.

Hooks are added here when an engine starts calling them (polyglot spec, AST
checks, import parsing, call-graph loading, gate steps, profiling). A hook a
language does not support is ``None``.
"""

from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType

from audit_code.adapters.base import LanguageAdapter
from audit_code.engines.polyglot.types import LangSpec


@dataclass(frozen=True)
class Tool:
    """An external tool run as an audit module when its language is detected.

    ``name`` is the module name users select (``--skip``, ``[audit]``) and must
    stay stable; ``module`` exposes ``run(target_root) -> AuditResult``.
    """

    name: str
    label: str
    module: ModuleType


@dataclass(frozen=True)
class Language:
    """One supported language and the hooks engines call for it.

    ``spec`` feeds the polyglot engine; ``aliases`` are other names that select
    the same language (``typescript``); ``load_ast`` imports the language's
    tree-sitter rule pack on demand and returns its ``run(root, files)``;
    ``tools`` are the external tools run when the language is detected.
    """

    name: str
    adapter: type[LanguageAdapter] | None = None
    spec: LangSpec | None = None
    aliases: tuple[str, ...] = ()
    load_ast: Callable[[], Callable] | None = None
    tools: tuple[Tool, ...] = ()

    def __post_init__(self) -> None:
        for kind, got in (
            ("adapter", self.adapter and self.adapter.language),
            ("spec", self.spec and self.spec.language),
        ):
            if got and got != self.name:
                raise ValueError(
                    f"Language {self.name!r} registered with {kind} for {got!r}"
                )
