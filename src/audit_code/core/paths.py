"""One place that knows where the package and its run-by-path scripts live.

Several audits are executed as scripts (``python <file>``) and default their
target to the repository that contains the package. Computing that with a
fixed number of ``.parent`` hops breaks silently whenever a file moves, so
every such lookup goes through here instead.
"""

from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent.parent

# Scripts run by file path, keyed by stem, as paths inside the package.
# Moving one only changes this table.
_SCRIPTS: dict[str, str] = {
    "audit_gate": "engines/audit_gate.py",
    "audit_phd": "adapters/python/audit_phd.py",
    "audit_quality": "adapters/python/audit_quality.py",
    "audit_runtime": "adapters/python/audit_runtime.py",
    "audit_suite": "adapters/python/audit_suite.py",
    "audit_wiring": "adapters/python/audit_wiring.py",
    "prune_trace": "engines/prune_trace.py",
}

# The audit suite's own scripts. They hold the rules' patterns and run by
# path, so the wiring and runtime audits skip them when auditing this
# package; they used to be found by living at the package root.
_OWN_AUDIT_FILES = (
    "adapters/python/audit_deps.py",
    "adapters/python/audit_phd.py",
    "adapters/python/audit_quality.py",
    "adapters/python/audit_runtime.py",
    "adapters/python/audit_suite.py",
    "adapters/python/audit_wiring.py",
    "core/audit_config.py",
    "engines/audit_gate.py",
    "engines/run_all_audits.py",
)


def project_root() -> Path:  # audit: ok (used by run-by-path audit_*.py scripts)
    """Root of the repository that contains the package (``src/`` layout)."""
    return _PACKAGE_DIR.parent.parent


def script_path(name: str) -> Path:
    """Absolute path of a run-by-path audit script, by stem.

    Raises:
        KeyError: if ``name`` is not a registered script.
    """
    return _PACKAGE_DIR / _SCRIPTS[name]


def repo_script(name: str) -> Path:  # audit: ok (used by the audit_gate script)
    """A run-by-path script's path inside a checkout of this repository
    (``src/audit_code/...``), for running another copy's scripts.

    Raises:
        KeyError: if ``name`` is not a registered script.
    """
    return Path("src", "audit_code", *_SCRIPTS[name].split("/"))


def is_own_audit_script(  # audit: ok (used by the audit_* scripts)
    path: Path, root: Path
) -> bool:
    """Is *path* one of the audit suite's own scripts, not code under audit?

    True for a root-level ``audit_*.py`` / ``run_all_audits.py`` of the
    audited tree (the rule before the scripts moved, kept for every project),
    and for this package's own audit scripts wherever they live.
    """
    if path.parent == root and (
        path.name.startswith("audit_") or path.name == "run_all_audits.py"
    ):
        return True
    resolved = path.resolve()
    return any(resolved == _PACKAGE_DIR / rel for rel in _OWN_AUDIT_FILES)
