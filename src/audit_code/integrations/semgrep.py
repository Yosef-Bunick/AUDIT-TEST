"""Semgrep integration — real implementation."""

import json
import shutil
import subprocess
from pathlib import Path

from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity


def run(target_root: Path, timeout: int = 300) -> AuditResult:
    """Run semgrep against the target project."""
    exe = shutil.which("semgrep")
    if not exe:
        return AuditResult(
            audit_id="semgrep",
            status=AuditStatus.SKIP,
            tool_missing=True,
            stdout="SKIP: semgrep not installed (pip install semgrep)",
        )

    try:
        proc = subprocess.run(
            [
                exe,
                "scan",
                "--config",
                "p/python",
                "--json",
                "--quiet",
                "--metrics",
                "off",
                ".",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(target_root),
        )
    except subprocess.TimeoutExpired:
        return AuditResult(
            audit_id="semgrep",
            status=AuditStatus.CRASH,
            stderr=f"timed out after {timeout}s",
        )

    out = (proc.stdout or "").strip()
    if proc.returncode not in (0, 1):
        return AuditResult(
            audit_id="semgrep",
            status=AuditStatus.CRASH,
            stderr=proc.stderr or f"exit {proc.returncode}",
        )

    findings: list[Finding] = []
    high = medium = info = 0

    if out:
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return AuditResult(
                audit_id="semgrep",
                status=AuditStatus.ERROR,
                stderr="could not parse semgrep JSON output",
            )

        for r in data.get("results", []):
            sev_map = {"ERROR": Severity.HIGH, "WARNING": Severity.MEDIUM}
            sev = sev_map.get(r.get("extra", {}).get("severity", ""), Severity.INFO)
            if sev == Severity.HIGH:
                high += 1
            elif sev == Severity.MEDIUM:
                medium += 1
            else:
                info += 1

            findings.append(
                Finding(
                    rule_id=r.get("check_id", "semgrep"),
                    severity=sev,
                    message=r.get("extra", {}).get("message", ""),
                    file=r.get("path", ""),
                    line=r.get("start", {}).get("line"),
                    source="semgrep",
                )
            )

    status = (
        AuditStatus.FAIL
        if high
        else (AuditStatus.WARN if (medium or info) else AuditStatus.PASS)
    )

    return AuditResult(
        audit_id="semgrep",
        status=status,
        findings=findings,
        high=high,
        medium=medium,
        info=info,
        stdout=out[:5000] if out else "no findings",
    )
