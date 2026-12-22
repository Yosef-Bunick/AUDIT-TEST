"""opam-osv integration — known-vulnerability scan for OCaml dependencies.

The OCaml counterpart of quality's Q4 (pip-audit): every package pinned in an
opam lockfile is checked against the OSV database, which carries the OCaml
security team's OSEC advisories (ecosystem ``opam``). Only *locked* versions
are checked — a plain ``*.opam`` file gives ranges, not what actually builds —
so a project without a lockfile is an honest SKIP, never a pass.

Lockfiles read:
  * ``*.opam.locked`` (``opam lock`` / ``opam-monorepo``):
    ``depends: [ "pkg" {= "1.2.3"} ... ]``
  * ``dune.lock/*.pkg`` (dune package management): ``(version 1.2.3)``

The lookup itself (network use, AUDIT_NO_NETWORK) is in ``core/osv.py``.
"""

import re
from pathlib import Path

from audit_code.core import osv
from audit_code.core.audit_shared import configured_encoding

AUDIT_ID = "opam-osv"
_LOCKED_DEP = re.compile(r'"([A-Za-z0-9_+.-]+)"\s*\{\s*=\s*"([^"]+)"')
_DEPENDS = re.compile(r"\bdepends\s*:\s*\[(.*?)\]", re.S)
_PKG_VERSION = re.compile(r"\(version\s+([^\s)]+)\)")


def locked_packages(root: Path) -> dict[tuple[str, str], str]:
    """``{(name, version): lockfile}`` for every pinned opam package."""
    enc = configured_encoding(root)
    pins: dict[tuple[str, str], str] = {}
    for lock in sorted(root.glob("*.opam.locked")):
        text = lock.read_text(encoding=enc, errors="replace")
        for block in _DEPENDS.findall(text):
            for name, version in _LOCKED_DEP.findall(block):
                pins.setdefault((name, version), lock.name)
    lock_dir = root / "dune.lock"
    if lock_dir.is_dir():
        for pkg in sorted(lock_dir.glob("*.pkg")):
            m = _PKG_VERSION.search(pkg.read_text(encoding=enc, errors="replace"))
            if m:
                pins.setdefault((pkg.stem, m.group(1)), f"dune.lock/{pkg.name}")
    return pins


def query_osv(pins: list[tuple[str, str]], timeout: int = 30) -> list[list[str]]:
    """Vulnerability ids per ``(name, version)``, in order."""
    return osv.query(pins, "opam", timeout)


def run(target_root, timeout=300):
    return osv.audit_pins(
        AUDIT_ID,
        "ocaml",
        "opam-vulnerable-dep",
        locked_packages(Path(target_root)),
        lambda pins, t: query_osv(pins, timeout=t),
        no_lockfile="no opam lockfile (*.opam.locked or dune.lock/) — pinned "
        "versions unknown; run `opam lock` to enable the CVE scan",
        timeout=timeout,
    )
