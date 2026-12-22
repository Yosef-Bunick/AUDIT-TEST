"""cargo-osv integration — known-vulnerability scan of Cargo.lock.

Every crates.io package pinned in a ``Cargo.lock`` is checked against OSV,
which carries the RustSec advisories. RustSec also files notices that are not
vulnerabilities: those are graded down (unsound MEDIUM, unmaintained INFO)
instead of blocking like one. The lookup itself is in ``core/osv.py``.
"""

import http.client
import re
from pathlib import Path

from audit_code.adapters.base import iter_source_files
from audit_code.core import osv
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import Severity

AUDIT_ID = "cargo-osv"
_PACKAGE = re.compile(r"(?ms)^\[\[package\]\]\s*$(.*?)(?=^\[|\Z)")
_FIELD = re.compile(r'(?m)^(name|version|source)\s*=\s*"([^"]+)"')
_NOTICES = {
    "unsound": (Severity.MEDIUM, "unsound API"),
    "unmaintained": (Severity.INFO, "unmaintained"),
    "notice": (Severity.INFO, "security notice"),
}


def locked_packages(root: Path) -> dict[tuple[str, str], str]:
    """``{(name, version): lockfile}`` for every crates.io package; path and
    git dependencies are not in OSV."""
    pins: dict[tuple[str, str], str] = {}
    for lock in sorted(iter_source_files(root, (".lock",))):
        if lock.name != "Cargo.lock":
            continue
        text = lock.read_text(encoding=configured_encoding(root), errors="replace")
        rel = lock.relative_to(root).as_posix()
        for block in _PACKAGE.findall(text):
            fields = dict(_FIELD.findall(block))
            if "crates.io-index" in fields.get("source", ""):
                pins.setdefault((fields["name"], fields["version"]), rel)
    return pins


def query_osv(pins: list[tuple[str, str]], timeout: int = 30) -> list[list[str]]:
    """Advisory ids per ``(name, version)``, in order."""
    return osv.query(pins, "crates.io", timeout)


def _notice_kind(vuln_id: str) -> str | None:
    """RustSec's `informational` class, or None for a real vulnerability."""
    if not vuln_id.startswith("RUSTSEC-"):
        return None
    try:
        record = osv.advisory(vuln_id)
    except (OSError, http.client.HTTPException, ValueError):
        return None  # cannot tell: treat it as a vulnerability
    for affected in record.get("affected", []):
        kind = (affected.get("database_specific") or {}).get("informational")
        if kind:
            return kind
    return None


def _grade(ids: list[str]) -> tuple[Severity, str]:
    kinds = {_notice_kind(i) for i in ids}
    for kind, graded in _NOTICES.items():  # worst first
        if kinds <= set(_NOTICES) and kind in kinds:
            return graded
    return Severity.HIGH, "known vulnerabilities"


def run(target_root, timeout=300):
    return osv.audit_pins(
        AUDIT_ID,
        "rust",
        "cargo-vulnerable-dep",
        locked_packages(Path(target_root)),
        lambda pins, t: query_osv(pins, timeout=t),
        no_lockfile="no Cargo.lock with crates.io packages — pinned versions "
        "unknown; run `cargo generate-lockfile` to enable the scan",
        timeout=timeout,
        grade=_grade,
    )
