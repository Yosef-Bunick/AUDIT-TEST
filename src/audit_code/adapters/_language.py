"""The interface every language implements, so engines can treat them alike.

A language lives in ``adapters/<name>/`` and is listed once in
``adapters/_registry.py``. Engines (``engines/``, ``cli/``) reach a language
only through its :class:`Language` record, never by importing
``audit_code.adapters.<name>`` directly; ``tests/test_layout.py`` enforces it.

Hooks are added here when an engine starts calling them (polyglot spec, AST
checks, import parsing, call-graph loading, gate steps, profiling). A hook a
language does not support is ``None``.
"""

from dataclasses import dataclass

from audit_code.adapters.base import LanguageAdapter


@dataclass(frozen=True)
class Language:
    """One supported language: its canonical name and its adapter."""

    name: str
    adapter: type[LanguageAdapter] | None = None

    def __post_init__(self) -> None:
        if self.adapter is not None and self.adapter.language != self.name:
            raise ValueError(
                f"Language {self.name!r} registered with adapter for "
                f"{self.adapter.language!r}"
            )
