"""The optional packages behind each language, and how to install them.

``pip install audit-test`` brings the portable rules only. What a language
needs beyond that is an extra named after it (``audit-test[rust]``), listed in
``pyproject.toml`` and, as import names, in its registry entry. A project whose
extra is missing gets told so by every command: less was checked than could be.
"""

import shutil
import sys
from collections.abc import Iterable
from importlib.util import find_spec
from pathlib import Path


def installed(package: str) -> bool:
    """Importable here, or a program on PATH (ruff, black, ...)."""
    return find_spec(package) is not None or shutil.which(package) is not None


def install_command(names: Iterable[str]) -> str:
    """Quoted, since PowerShell and zsh both treat bare brackets specially."""
    return f'pip install "audit-test[{",".join(names)}]"'


def missing_packages(language: str) -> list[str]:
    """The packages of *language*'s extra that are not installed."""
    from audit_code.adapters._registry import LANGUAGES

    for lang in LANGUAGES:
        if language == lang.name or language in lang.aliases:
            return [p for p in lang.packages if not installed(p)]
    return []


def missing_note(language: str) -> str:
    """Why a step for *language* could not run, with the command that fixes it."""
    packages = ", ".join(missing_packages(language)) or f"{language} packages"
    return f"{packages} not installed — {install_command([language])}"


def missing_languages(root: Path) -> list[str]:
    """Languages found under *root* whose extra is not (fully) installed."""
    from audit_code.adapters._registry import LANGUAGES

    return [
        lang.name
        for lang in LANGUAGES
        if lang.adapter is not None
        and any(not installed(p) for p in lang.packages)
        and lang.adapter.detect(root)
    ]


def warn_missing(root: Path) -> None:
    """Say on stderr, so JSON output stays clean, what was not fully checked."""
    names = missing_languages(root)
    if names:
        print(
            f"NOTE: not everything was checked for {', '.join(names)}. "
            f"To add the missing parts:\n  {install_command(names)}",
            file=sys.stderr,
        )
