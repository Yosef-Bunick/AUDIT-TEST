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

Network: one HTTPS POST of ``(name, version)`` pairs to api.osv.dev — the same
data pip-audit sends for Python. Unreachable network → SKIP with a note.
``AUDIT_NO_NETWORK=1`` turns the lookup off.
"""

import http.client
import json
import os
import re
from pathlib import Path

from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity

AUDIT_ID = "opam-osv"
_OSV_HOST = "api.osv.dev"
_OSV_BATCH = "/v1/querybatch"
_OSV_BATCH_MAX = 1000
_LOCKED_DEP = re.compile(r'"([A-Za-z0-9_+.-]+)"\s*\{\s*=\s*"([^"]+)"')
_DEPENDS = re.compile(r"\bdepends\s*:\s*\[(.*?)\]", re.S)
_PKG_VERSION = re.compile(r"\(version\s+([^\s)]+)\)")


def _skip(reason: str) -> AuditResult:
    return AuditResult(
        audit_id=AUDIT_ID, status=AuditStatus.SKIP, stdout=f"SKIP: {reason}"
    )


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
    """Vulnerability ids per ``(name, version)``, in order (OSV querybatch)."""
    body = json.dumps(
        {
            "queries": [
                {"package": {"name": n, "ecosystem": "opam"}, "version": v}
                for n, v in pins
            ]
        }
    ).encode()
    # HTTPSConnection, not urlopen: TLS to a fixed host by construction, so no
    # scheme (file:, ftp:) can ever be smuggled in.
    conn = http.client.HTTPSConnection(_OSV_HOST, timeout=timeout)
    try:
        conn.request("POST", _OSV_BATCH, body, {"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"OSV HTTP {resp.status}")
        data = json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()
    return [[v["id"] for v in r.get("vulns", [])] for r in data.get("results", [])]


def run(target_root, timeout=300):
    root = Path(target_root)
    pins = locked_packages(root)
    if not pins:
        return _skip(
            "no opam lockfile (*.opam.locked or dune.lock/) — pinned versions "
            "unknown; run `opam lock` to enable the CVE scan"
        )
    if os.environ.get("AUDIT_NO_NETWORK"):
        return _skip("AUDIT_NO_NETWORK set — OSV lookup disabled")
    keys = sorted(pins)
    try:
        ids: list[list[str]] = []
        for i in range(0, len(keys), _OSV_BATCH_MAX):  # OSV caps a batch
            ids += query_osv(keys[i : i + _OSV_BATCH_MAX], timeout=min(timeout, 60))
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return _skip(f"OSV unreachable ({exc.__class__.__name__}) — not checked")
    findings = [
        Finding(
            rule_id="opam-vulnerable-dep",
            severity=Severity.HIGH,
            message=f"{name} {version}: known vulnerabilities {', '.join(vids)}",
            file=pins[(name, version)],
            language="ocaml",
            source=AUDIT_ID,
            suggestion="upgrade past the fixed version listed at https://osv.dev",
        )
        for (name, version), vids in zip(keys, ids)
        if vids
    ]
    summary = (
        f"{len(findings)} of {len(keys)} locked opam packages have known "
        "vulnerabilities"
        if findings
        else f"opam-osv: no known vulnerabilities ({len(keys)} locked packages)"
    )
    return AuditResult(
        audit_id=AUDIT_ID,
        status=AuditStatus.FAIL if findings else AuditStatus.PASS,
        findings=findings,
        stdout=summary,
    )
