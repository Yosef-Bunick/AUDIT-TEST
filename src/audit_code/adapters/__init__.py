"""Language adapters — one folder per supported language.

The list of languages lives in ``_registry.py``; this module exposes the
adapter classes from it.
"""

from pathlib import Path

from audit_code.adapters._registry import LANGUAGES

ALL = [lang.adapter for lang in LANGUAGES if lang.adapter is not None]


def discover(target_root: Path) -> list:
    """Return the adapter classes for every language detected in the target.

    Detection only — the runner decides when to run syntax checks and test
    suites so their results land in the report.
    """
    return [a for a in ALL if a.detect(target_root)]
