"""One place that knows where the package and its run-by-path scripts live.

Several audits are executed as scripts (``python <file>``) and default their
target to the repository that contains the package. Computing that with a
fixed number of ``.parent`` hops breaks silently whenever a file moves, so
every such lookup goes through here instead.
"""

from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent.parent

# Scripts run by file path, keyed by stem. Moving one only changes this table.
_SCRIPTS: dict[str, str] = {
    "audit_gate": "audit_gate.py",
    "audit_phd": "audit_phd.py",
    "audit_quality": "audit_quality.py",
    "audit_runtime": "audit_runtime.py",
    "audit_suite": "audit_suite.py",
    "audit_wiring": "audit_wiring.py",
    "prune_trace": "prune_trace.py",
}


def project_root() -> Path:  # audit: ok (used by run-by-path audit_*.py scripts)
    """Root of the repository that contains the package (``src/`` layout)."""
    return _PACKAGE_DIR.parent.parent


def script_path(name: str) -> Path:
    """Absolute path of a run-by-path audit script, by stem.

    Raises:
        KeyError: if ``name`` is not a registered script.
    """
    return _PACKAGE_DIR / _SCRIPTS[name]
