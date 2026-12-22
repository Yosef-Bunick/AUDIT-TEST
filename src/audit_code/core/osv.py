"""Known-vulnerability lookup for locked dependencies, against OSV.

The counterpart of quality's Q4 (pip-audit) for other ecosystems. A language
passes the exact versions its lockfile pins; ranges are not what builds, so a
project without a lockfile is a SKIP, never a pass.

Network: one HTTPS POST of ``(name, version)`` pairs to api.osv.dev, the same
data pip-audit sends for Python. An unreachable network is a SKIP with a note;
``AUDIT_NO_NETWORK=1`` turns the lookup off.
"""

import http.client
import json
import os
from collections.abc import Callable
from urllib.parse import quote

from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity

_HOST = "api.osv.dev"
_BATCH_PATH = "/v1/querybatch"
_BATCH_MAX = 1000

# (name, version)
Pin = tuple[str, str]


def _request(method: str, path: str, timeout: int, body: bytes | None = None) -> dict:
    # HTTPSConnection, not urlopen: TLS to a fixed host by construction, so no
    # scheme (file:, ftp:) can ever be smuggled in.
    conn = http.client.HTTPSConnection(_HOST, timeout=timeout)
    try:
        conn.request(method, path, body, {"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"OSV HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def query(pins: list[Pin], ecosystem: str, timeout: int = 30) -> list[list[str]]:
    """Vulnerability ids per pin, in order (OSV querybatch)."""
    queries = [
        {"package": {"name": n, "ecosystem": ecosystem}, "version": v} for n, v in pins
    ]
    body = json.dumps({"queries": queries}).encode()
    data = _request("POST", _BATCH_PATH, timeout, body)
    return [[v["id"] for v in r.get("vulns", [])] for r in data.get("results", [])]


def advisory(vuln_id: str, timeout: int = 30) -> dict:
    """The full OSV record of one advisory."""
    return _request("GET", f"/v1/vulns/{quote(vuln_id, safe='')}", timeout)


def _skip(audit_id: str, reason: str) -> AuditResult:
    return AuditResult(
        audit_id=audit_id, status=AuditStatus.SKIP, stdout=f"SKIP: {reason}"
    )


def audit_pins(
    audit_id: str,
    language: str,
    rule_id: str,
    pins: dict[Pin, str],
    lookup: Callable[[list[Pin], int], list[list[str]]],
    *,
    no_lockfile: str,
    timeout: int,
    grade: Callable[[list[str]], tuple[Severity, str]] | None = None,
) -> AuditResult:
    """Look up every pin (``{(name, version): lockfile}``) and report hits.

    *grade(ids)* may lower a hit's severity and say why; without it every hit
    is a HIGH known vulnerability.
    """
    if not pins:
        return _skip(audit_id, no_lockfile)
    if os.environ.get("AUDIT_NO_NETWORK"):
        return _skip(audit_id, "AUDIT_NO_NETWORK set — OSV lookup disabled")
    keys = sorted(pins)
    findings: list[Finding] = []
    try:
        ids: list[list[str]] = []
        for i in range(0, len(keys), _BATCH_MAX):  # OSV caps a batch
            ids += lookup(keys[i : i + _BATCH_MAX], min(timeout, 60))
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return _skip(
            audit_id, f"OSV unreachable ({exc.__class__.__name__}) — not checked"
        )
    for (name, version), vids in zip(keys, ids):
        if not vids:
            continue
        severity, what = (
            grade(vids) if grade else (Severity.HIGH, "known vulnerabilities")
        )
        findings.append(
            Finding(
                rule_id=rule_id,
                severity=severity,
                message=f"{name} {version}: {what} {', '.join(vids)}",
                file=pins[(name, version)],
                language=language,
                source=audit_id,
                suggestion="upgrade past the fixed version listed at https://osv.dev",
            )
        )
    high = any(f.severity == Severity.HIGH for f in findings)
    return AuditResult(
        audit_id=audit_id,
        status=(
            AuditStatus.FAIL
            if high
            else AuditStatus.WARN if findings else AuditStatus.PASS
        ),
        findings=findings,
        stdout=(
            f"{len(findings)} of {len(keys)} locked {language} packages have "
            "advisories"
            if findings
            else f"{audit_id}: no known vulnerabilities ({len(keys)} locked packages)"
        ),
    )
