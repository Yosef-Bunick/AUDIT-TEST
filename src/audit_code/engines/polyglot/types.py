"""Rule and language-spec types for the portable regex engine.

Every language's spec is built from these. This module imports nothing from
the language registry, so specs can live in adapters/<lang>/ without a cycle.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from audit_code.core.models import Severity


@dataclass(frozen=True)
class Rule:
    """One regex-based finding rule."""

    rule_id: str
    severity: Severity
    message: str
    pattern: re.Pattern
    # Skip the rule for a whole file whose text matches this (a file-level
    # context that makes the pattern legitimate there).
    unless_file: re.Pattern | None = None


@dataclass(frozen=True)
class DefPattern:
    """How a definition of a symbol looks, and whether a match is 'public'.

    ``regex`` must expose a named group ``name``. If ``public`` is set and it
    matches the source line, the symbol is treated as exported API and never
    flagged dead (we can only be confident about local symbols).
    """

    regex: re.Pattern
    public: re.Pattern | None = None


@dataclass(frozen=True)
class LangSpec:
    """Everything the portable scanners need to reason about one language."""

    language: str
    extensions: tuple[str, ...] = ()
    defs: tuple[DefPattern, ...] = ()
    phd_rules: tuple[Rule, ...] = ()
    runtime_rules: tuple[Rule, ...] = ()
    supports_wiring: bool = True
    # Blanks comments (keeping newlines) before this language's own rules and
    # the wiring scan run, so prose inside a comment is neither a finding nor
    # a "reference". Shared rules (debt markers, secrets) still see raw text.
    mask: Callable[[str], str] | None = None
    # (relative path, text) -> text for the phd/runtime rules, when they need
    # more hidden than ``mask`` hides (string contents, test code). Wiring keeps
    # using ``mask``: a name inside a string can still be a real reference.
    mask_rules: Callable[[str, str], str] | None = None
    # (path, text) -> [(name, line)]: the definitions nothing outside the
    # project can reach, found by the language's own parser. Replaces ``defs``;
    # a missing grammar (ModuleNotFoundError) falls back to them.
    local_defs: Callable[[Path, str], list[tuple[str, int]]] | None = None
    # (path, corpus, root) -> True for a file whose every definition is public
    # API (e.g. an OCaml library .ml with no .mli): wiring flags nothing there.
    exports_all: Callable[[Path, dict[Path, str], Path], bool] | None = None


def rule(rule_id, severity, message, pattern, flags=0, unless_file=None) -> Rule:
    """Build a :class:`Rule` from raw regex strings."""
    return Rule(
        rule_id,
        severity,
        message,
        re.compile(pattern, flags),
        re.compile(unless_file) if unless_file else None,
    )


def defp(regex, public=None) -> DefPattern:
    """Build a :class:`DefPattern` from raw regex strings."""
    return DefPattern(re.compile(regex), re.compile(public) if public else None)
