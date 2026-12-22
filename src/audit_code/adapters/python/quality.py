"""quality.py - external-tool quality gates + EXECUTION-verified coverage.

Q1 [MEDIUM] black --check
Q2 [MEDIUM/HIGH] ruff lint (I=import-order, S=security)
Q3 [MEDIUM] mypy
Q4 [HIGH] CVE scan
Q5 [MEDIUM] per-def EXECUTION coverage
Q6 [MEDIUM] docstring coverage
Q7 [MEDIUM] test hygiene
Q8 [INFO] mutation testing (opt-in)
"""

import argparse as _argparse
import ast
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from audit_code.adapters.python.manifests import (
    declared_dependencies,
    manifest_sources,
)
from audit_code.adapters.python.testpaths import discover_test_dirs
from audit_code.core.audit_shared import (
    force_utf8_streams,
    read_and_parse,
    should_audit,
)
from audit_code.core.config import (
    DOC_THRESHOLD_PCT,
    MIN_FLAG_BODY_LINES,
    TOOL_TIMEOUT,
)  # noqa: E402
from audit_code.engines.extras import missing_packages
from audit_code.core.models import (
    AuditResult,
    AuditStatus,
    Finding,
    Severity,
)

EXCLUDE_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    "graphify-out",
    "sandbox",
    ".ruff_cache",
    ".pytest_cache",
    "scratch",
    "dist",
    "build",
    ".eggs",
    "bunick-ai-desktop",
    "logs",
    "eval_results",
    "golden_tasks",
    "fixes and info",
    ".vscode",
    ".idea",
}


def _tool(name: str, target_root: Path) -> str | None:
    try:
        spec = importlib.util.find_spec(name.replace("-", "_"))
        if spec is not None:
            locs = list(getattr(spec, "submodule_search_locations", None) or [])
            origin = spec.origin or (locs[0] if locs else "")
            if origin:
                origin_path = Path(origin).resolve()
                # If inside target_root but under .venv/ or venv/, it's a
                # legitimate installed package, not a project shadow.
                in_venv = any(p in (".venv", "venv") for p in origin_path.parts)
                if origin:
                    origin_path = Path(origin).resolve()
                    in_venv = any(p in (".venv", "venv") for p in origin_path.parts)
                    if not origin_path.is_relative_to(target_root) or in_venv:
                        return f"{sys.executable} -m {name.replace('-', '_')}"
    except (ImportError, ValueError):
        pass
    return shutil.which(name)


def _run(
    cmd: list, cwd: Path, timeout: int = TOOL_TIMEOUT, env=None
) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, f"[timed out after {timeout}s]"
    except OSError as e:
        return -2, f"[failed to launch: {e}]"


def _rel(root: Path, p: Path) -> Path:
    try:
        return p.relative_to(root)
    except ValueError:
        return p


def _as_dirs(tests_dir) -> list[Path]:
    """Accept a single Path or a sequence of them (projects may declare several
    `testpaths`). Kept tolerant so older callers passing one Path still work."""
    if tests_dir is None:
        return []
    if isinstance(tests_dir, (str, Path)):
        return [Path(tests_dir)]
    return [Path(d) for d in tests_dir]


def _py_files(root: Path, tests_dir) -> tuple[list[Path], list[Path]]:
    dirs = _as_dirs(tests_dir)
    prod: list[Path] = []
    tests: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            py_file = Path(dirpath) / fn
            if any(part in EXCLUDE_DIRS for part in py_file.parts):
                continue
            if not should_audit(py_file):  # honour active focus group
                continue
            is_test = any(d in py_file.parents or py_file.parent == d for d in dirs)
            (tests if is_test else prod).append(py_file)
    return prod, tests


def _def_spans(path: Path) -> list[tuple[str, int, int, int]]:
    """(qualname, def_line, body_start, body_end) for every function."""
    # warm shared cache: wiring/phd/runtime already parsed this file in-process
    _txt, tree, _err = read_and_parse(path)
    if tree is None:
        return []
    out = []

    def walk(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                body_start = child.body[0].lineno
                body_end = max(getattr(n, "end_lineno", body_start) for n in child.body)
                out.append((name, child.lineno, body_start, body_end))
                walk(child, prefix=f"{name}.")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix=f"{prefix}{child.name}.")

    walk(tree)
    return out


# ── Q5 coverage cache ─────────────────────────────────────────────────────────
# Quality-only mode (e.g. `audit-test q v`) has no `suite` audit to share a
# coverage run with, so Q5 would run the whole test suite again. Cache the
# `.coverage` data keyed by a byte-fingerprint of every source + test file: a
# hit means the code is identical, so the coverage result is provably the same
# and a full rerun is skipped. Any edit changes the fingerprint and reruns.


# Ceiling on the suite Q5 will run ITSELF (no shared/cached coverage available).
# Q5 is a coverage *reading*; it should piggyback on the suite audit's run, not
# launch thousands of tests on its own initiative.
_Q5_MAX_TEST_FILES = int(os.environ.get("AUDIT_Q5_MAX_TEST_FILES", "200"))


def _q5_cache_dir(root: Path) -> Path:
    """Persistent, per-project directory for the Q5 coverage cache."""
    key = hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / "audit_q5_cache" / key


def _q5_fingerprint(root: Path, tests_dir, pytest_extra: str = "") -> str:
    """Content hash of every source + test .py plus the pytest invocation."""
    prod, tests = _py_files(root, tests_dir)
    h = hashlib.sha256()
    h.update(b"q5-cache-v1\0")
    h.update(pytest_extra.encode("utf-8") + b"\0")
    for p in sorted(prod + tests):
        try:
            h.update(str(p.relative_to(root)).encode("utf-8") + b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
        except (OSError, ValueError):
            continue
    return h.hexdigest()


def _q5_cache_load(root: Path, fingerprint: str) -> Path | None:
    """Return the cached .coverage path if it matches *fingerprint*, else None."""
    if os.environ.get("AUDIT_NO_Q5_CACHE"):
        return None
    cache = _q5_cache_dir(root)
    key_file = cache / "key"
    cov_file = cache / "cov.coverage"
    try:
        if (
            key_file.exists()
            and cov_file.exists()
            and key_file.read_text(encoding="utf-8") == fingerprint
        ):
            return cov_file
    except OSError:
        return None
    return None


def _q5_cache_save(root: Path, fingerprint: str, data_file: Path) -> None:
    """Persist *data_file* as the Q5 coverage cache for *fingerprint* (best-effort)."""
    cache = _q5_cache_dir(root)
    try:
        cache.mkdir(parents=True, exist_ok=True)
        shutil.copy2(data_file, cache / "cov.coverage")
        (cache / "key").write_text(fingerprint, encoding="utf-8")
    except OSError:
        pass


def _q0_syntax(root, prod, test_files, findings, counts, out):
    """Q0: every .py file must parse."""
    bad = []
    for p in prod + test_files:
        # warm shared cache first; re-parse only broken files to recover the
        # structured SyntaxError (lineno/msg) for the finding message
        txt, tree, err = read_and_parse(p)
        if txt is None or tree is not None:
            continue
        try:
            ast.parse(txt)
        except SyntaxError as e:
            bad.append(f"{p.relative_to(root)}:{e.lineno}  {e.msg}")
    out.append("=" * 74)
    out.append(f"Q0 [HIGH] files that do not PARSE - {len(bad)} finding(s)")
    out.append("=" * 74)
    counts["HIGH"] += len(bad)
    for b in bad[:15]:
        out.append(f"  {b}")
        findings.append(
            Finding(rule_id="Q0", severity=Severity.HIGH, message=b, source="quality")
        )
    if not bad:
        out.append("  every .py file parses")
    out.append("")


def _q1_black(target_root, root, fix, findings, counts, out):
    """Q1: black formatting drift (or apply it with --fix)."""
    tool = _tool("black", target_root)
    out.append("=" * 74)
    out.append("Q1 [MEDIUM] black formatting drift")
    out.append("=" * 74)
    if not tool:
        out.append("  SKIP: black not installed — pip install 'audit-test[python]'")
        out.append("")
        return
    excl = "|".join(re.escape(d) for d in sorted(EXCLUDE_DIRS))
    if fix:
        rc, res = _run(tool.split() + [".", "--extend-exclude", excl], root)
        changed = len(re.findall(r"^reformatted (.+)$", res, re.MULTILINE))
        msg = (
            f"\n  black: {changed} file(s) reformatted"
            if changed
            else "\n  black: already clean"
        )
        out.append(msg)
        print(msg)
        out.append("")
        return
    rc, res = _run(tool.split() + ["--check", ".", "--extend-exclude", excl], root)
    files = re.findall(r"^would reformat (.+)$", res, re.MULTILINE)
    if rc == 0:
        out.append("  formatted cleanly")
    elif not files and rc != 1:
        out.append(f"  SKIP: black errored: {res.strip()[:200]}")
    else:
        counts["MEDIUM"] += len(files)
        out.append(f"  {len(files)} file(s) would be reformatted (first 15):")
        for f in files[:15]:
            out.append(f"    {f}")
            findings.append(
                Finding(
                    rule_id="Q1",
                    severity=Severity.MEDIUM,
                    message=f"would reformat {f}",
                    source="quality",
                )
            )
    out.append("")


_RUFF_CHECK_ARGS = [
    "check",
    ".",
    "--select",
    "E,F,W,I,B,S",
    "--ignore",
    "S101,S105,S110,S112,S603,S607,B007,B023,B905,E501",
]


def _q2_record(raw, findings, counts, out, *, verbose_parse_fail, root=None):
    """Parse ruff JSON output and record findings; returns (security, lint)."""
    try:
        ruff_findings = json.loads(raw[raw.index("[") : raw.rindex("]") + 1])
    except (ValueError, json.JSONDecodeError):
        if verbose_parse_fail:
            out.append(f"  SKIP: could not parse ruff output: {raw.strip()[:200]}")
            out.append("")
        ruff_findings = []
    sec = [f for f in ruff_findings if str(f.get("code", "")).startswith("S")]
    lint = [f for f in ruff_findings if not str(f.get("code", "")).startswith("S")]
    counts["HIGH"] += len(sec)
    counts["MEDIUM"] += len(lint)
    for sev, items in ((Severity.HIGH, sec), (Severity.MEDIUM, lint)):
        for f in items:
            fname = f.get("filename")
            if fname and root:
                try:
                    fname = str(Path(fname).relative_to(root))
                except ValueError:
                    pass
            findings.append(
                Finding(
                    rule_id="Q2",
                    severity=sev,
                    message=f"{f.get('code')}: {f.get('message', '')}",
                    file=fname,
                    line=(f.get("location") or {}).get("row"),
                    source="quality",
                )
            )
    return sec, lint


def _q2_ruff(target_root, root, fix, findings, counts, out):
    """Q2: ruff lint — security (S*) reads as HIGH, the rest MEDIUM."""
    tool = _tool("ruff", target_root)
    out.append("=" * 74)
    out.append("Q2 [MEDIUM/HIGH] ruff lint (I=import-order, S=security->HIGH)")
    out.append("=" * 74)
    if not tool:
        out.append("  SKIP: ruff not installed — pip install 'audit-test[python]'")
        out.append("")
        return
    if fix:
        rc, res = _run(tool.split() + _RUFF_CHECK_ARGS + ["--fix", "--exit-zero"], root)
        fixed_count = len(re.findall(r"^Fixed \d", res, re.MULTILINE)) or (
            1 if "fixed" in res.lower() else 0
        )
        msg = f"\n  ruff: {fixed_count} issue(s) auto-fixed"
        out.append(msg)
        print(msg)
        # Still report remaining unfixable issues
        out.append("  re-running check for remaining issues...")
        rc2, res2 = _run(
            tool.split()
            + _RUFF_CHECK_ARGS
            + ["--output-format", "json", "--exit-zero"],
            root,
        )
        sec, lint = _q2_record(
            res2, findings, counts, out, verbose_parse_fail=False, root=root
        )
        out.append(f"  remaining — security (S*): {len(sec)}   lint/style: {len(lint)}")
        out.append("")
        return
    rc, res = _run(
        tool.split() + _RUFF_CHECK_ARGS + ["--output-format", "json", "--exit-zero"],
        root,
    )
    sec, lint = _q2_record(
        res, findings, counts, out, verbose_parse_fail=True, root=root
    )
    out.append(f"  security (S*): {len(sec)}   lint/style: {len(lint)}")
    out.append("")


def _q3_mypy(target_root, root, strict_mypy, findings, counts, out):
    """Q3: mypy type errors."""
    tool = _tool("mypy", target_root)
    out.append("=" * 74)
    out.append(
        f"Q3 [MEDIUM] mypy type errors ({'strict' if strict_mypy else 'default'})"
    )
    out.append("=" * 74)
    if not tool:
        out.append("  SKIP: mypy not installed — pip install 'audit-test[python]'")
        out.append("")
        return
    args = tool.split() + [
        ".",
        "--ignore-missing-imports",
        "--no-error-summary",
        "--follow-imports=silent",
        "--exclude",
        "|".join(sorted(EXCLUDE_DIRS)),
    ]
    if strict_mypy:
        args.append("--strict")
    rc, res = _run(args, root)
    errs = [line for line in res.splitlines() if ": error:" in line]
    if rc in (-1, -2):
        out.append(f"  SKIP: {res.strip()[:200]}")
    else:
        counts["MEDIUM"] += len(errs)
        if not errs:
            out.append("  clean")
        else:
            out.append(f"  {len(errs)} error(s) (first 10):")
            for line in errs[:10]:
                out.append(f"    {line[:120]}")
                # mypy line shape: path:line: error: message
                loc = re.match(r"(.+?):(\d+):", line)
                findings.append(
                    Finding(
                        rule_id="Q3",
                        severity=Severity.MEDIUM,
                        message=line[:200],
                        file=loc.group(1) if loc else None,
                        line=int(loc.group(2)) if loc else None,
                        source="quality",
                    )
                )
    out.append("")


_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _normalize_pkg(name: str) -> str:
    """PEP 503 normalization: lowercase, runs of -_. collapse to -."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_dependencies(root: Path) -> set[str]:
    """Top-level dependency names declared by the project (normalized).

    Delegates to audit_code.adapters.python.manifests, which — unlike the old nearest-manifest-
    only lookup — keeps searching sub-package manifests when the nearest one
    declares nothing (a tool-config-only root pyproject.toml). An empty set now
    genuinely means "this tree declares no dependencies anywhere", which is the
    only case where the environment fallback below is correct.
    """
    return declared_dependencies(root)


def _q4_cves(target_root, root, findings, counts, out):
    """Q4: known CVEs in dependencies.

    Scope: the installed environment is scanned, but findings are limited to
    packages the project actually declares (pyproject/requirements) — a shared
    interpreter full of other projects' packages must not fail this audit.
    Config: [quality] cve_scope = "auto" (default) | "project" | "environment".
    """
    from audit_code.core.config import load_project_config

    scope = str(
        (load_project_config(root).get("quality") or {}).get("cve_scope", "auto")
    ).lower()
    declared = _declared_dependencies(root) if scope != "environment" else set()
    project_scope = bool(declared) or scope == "project"

    out.append("=" * 74)
    label = "declared dependencies" if project_scope else "installed dependencies"
    out.append(f"Q4 [HIGH] known CVEs in {label}")
    out.append("=" * 74)
    # Make the scope decision auditable: which manifests were believed, or —
    # when nothing was found — say plainly that every unrelated package in the
    # interpreter is about to be reported against this repo.
    if declared:
        srcs = [str(_rel(root, s)) for s in manifest_sources(root)]
        out.append(f"  {len(declared)} declared dep(s) from: {', '.join(srcs) or '?'}")
    elif not project_scope:
        out.append(
            "  no dependency manifest found anywhere under this tree — "
            "falling back to the whole installed environment; findings may "
            "belong to other projects sharing this interpreter"
        )
    cve_found = False

    pip_audit = _tool("pip-audit", target_root)
    if pip_audit:
        cache_key = _q4_cache_key(pip_audit)
        res = _q4_cache_load(cache_key)
        if res is not None:
            rc = 1  # cached runs are stored only when they parsed as JSON
            out.append("  reusing cached pip-audit result (<24h, same env; ")
            out.append("  set AUDIT_NO_Q4_CACHE=1 to force a fresh scan)")
        else:
            rc, res = _run(
                pip_audit.split() + ["--progress-spinner", "off", "-f", "json"],
                root,
                timeout=300,
            )
        vulnerable = _q4_parse_pip_audit(res)
        if vulnerable is not None and rc not in (-1, -2):
            _q4_cache_store(cache_key, res)
            if project_scope:
                skipped = [v for v in vulnerable if v[0] not in declared]
                vulnerable = [v for v in vulnerable if v[0] in declared]
                if skipped:
                    out.append(
                        f"  {len(skipped)} vulnerable package(s) in the "
                        "environment are not declared by this project — "
                        "not counted: "
                        + ", ".join(sorted({name for name, _, _ in skipped})[:10])
                    )
            if not vulnerable:
                suffix = " (declared deps)" if project_scope else ""
                out.append(f"  pip-audit: no known vulnerabilities{suffix}")
                out.append("")
                return
            counts["HIGH"] += len(vulnerable)
            for name, version, vuln_ids in vulnerable:
                out.append(f"  {name} {version}: {', '.join(vuln_ids)}")
                findings.append(
                    Finding(
                        rule_id="Q4",
                        severity=Severity.HIGH,
                        message=f"{name} {version} has known vulnerabilities: "
                        f"{', '.join(vuln_ids)}",
                        source="quality",
                    )
                )
            out.append("")
            return

    for name, cargs in (
        ("pip-audit", ["--progress-spinner", "off"]),
        ("safety", ["check", "--output", "text"]),
    ):
        tool = _tool(name, target_root)
        if not tool:
            continue
        rc, res = _run(tool.split() + cargs, root, timeout=300)
        if rc in (-1, -2) or "error" in res.lower()[:200]:
            continue
        vulns = len(
            re.findall(r"(?i)\bvulnerabilit(?:y|ies) found|-> vuln|CVE-\d{4}", res)
        )
        if rc == 0 and not vulns:
            out.append(f"  {name}: no known vulnerabilities")
            cve_found = True
            break
        counts["HIGH"] += max(vulns, 1)
        cve_found = True
        out.append(f"  {name}: {max(vulns,1)} vulnerability signal(s)")
        findings.append(
            Finding(
                rule_id="Q4",
                severity=Severity.HIGH,
                message=f"{max(vulns,1)} vulnerabilities via {name}",
                source="quality",
            )
        )
        break
    if not cve_found:
        out.append("  SKIP: neither pip-audit nor safety installed")
    out.append("")


_Q4_CACHE_TTL_SECONDS = 24 * 3600  # CVE feeds update daily


def _q4_cache_key(tool_cmd: str) -> str:
    """Fingerprint of the audited environment + the exact tool that scans it.

    Keyed on installed name==version pairs (a changed env must miss) AND the
    resolved pip-audit command (a which()-found pip-audit may audit a
    different venv than this interpreter — never share cache across tools).
    """
    import importlib.metadata

    dists = sorted(
        f"{d.metadata['Name']}=={d.version}"
        for d in importlib.metadata.distributions()
        if d.metadata["Name"]
    )
    h = hashlib.sha256()
    h.update(b"q4-cache-v1\0")
    h.update(tool_cmd.encode("utf-8") + b"\0")
    h.update("\n".join(dists).encode("utf-8"))
    return h.hexdigest()[:32]


def _q4_cache_load(key: str) -> str | None:
    """Return the cached pip-audit JSON if fresh (<TTL) and same-env."""
    if os.environ.get("AUDIT_NO_Q4_CACHE"):
        return None
    f = Path(tempfile.gettempdir()) / "audit_q4_cache" / f"{key}.json"
    try:
        if f.exists() and (time.time() - f.stat().st_mtime) < _Q4_CACHE_TTL_SECONDS:
            return f.read_text(encoding="utf-8")
    except OSError:
        pass
    return None


def _q4_cache_store(key: str, res: str) -> None:
    """Store a successful (JSON-parseable) pip-audit result for reuse."""
    cache = Path(tempfile.gettempdir()) / "audit_q4_cache"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{key}.json").write_text(res, encoding="utf-8")
    except OSError:
        pass


def _q4_parse_pip_audit(res: str) -> list[tuple[str, str, list[str]]] | None:
    """Parse pip-audit JSON into [(normalized_name, version, [vuln ids])].

    None = output was not parseable JSON (caller falls back to text mode).
    """
    try:
        data = json.loads(res[res.index("{") : res.rindex("}") + 1])
    except (ValueError, json.JSONDecodeError):
        return None
    vulnerable = []
    for dep in data.get("dependencies", []):
        vulns = dep.get("vulns") or []
        if vulns:
            vulnerable.append(
                (
                    _normalize_pkg(dep.get("name", "")),
                    dep.get("version", "?"),
                    [v.get("id", "?") for v in vulns],
                )
            )
    return vulnerable


def _q5_obtain_coverage(root, tests_dir, pytest_extra, shared_cov, tmp, cache_key, out):
    """Locate or produce a .coverage data file: the suite audit's shared run,
    the byte-fingerprint cache, or a fresh run of the whole suite."""
    rc = 0
    if shared_cov is not None and shared_cov.exists() and shared_cov.stat().st_size > 0:
        # The suite audit already ran the whole suite under coverage;
        # reuse its data instead of a second full test run.
        out.append("  reusing the suite audit's coverage run (deduped — no second run)")
        return shared_cov, dict(os.environ, COVERAGE_FILE=str(shared_cov)), rc, False
    cached = _q5_cache_load(root, cache_key)
    if cached is not None:
        # Quality-only mode: no suite ran, but nothing changed since
        # the last coverage run, so reuse the cached .coverage.
        out.append(
            "  reusing cached Q5 coverage (source unchanged since last "
            "run; set AUDIT_NO_Q5_CACHE=1 to force a rerun)"
        )
        return cached, dict(os.environ, COVERAGE_FILE=str(cached)), rc, True
    # Guard against a surprise heavyweight run. Honouring the project's real
    # `testpaths` (instead of the old hardcoded `tests/`) can point Q5 at a
    # multi-thousand-test suite; launching that silently, from a *quality*
    # audit, is not acceptable. With no shared suite run and no cache, stop and
    # say so rather than burn the machine.
    _, test_files = _py_files(root, tests_dir)
    if len(test_files) > _Q5_MAX_TEST_FILES:
        out.append(
            f"  SKIP: {len(test_files)} test files under "
            f"{', '.join(str(d) for d in _as_dirs(tests_dir))} exceeds the "
            f"Q5 self-run cap ({_Q5_MAX_TEST_FILES}). Q5 reuses the `suite` "
            f"audit's coverage run when both run together — do that, or raise "
            f"AUDIT_Q5_MAX_TEST_FILES to opt into a full test run here."
        )
        return None, dict(os.environ), 0, False  # None = already explained
    data_file = tmp / ".coverage"
    env = dict(os.environ, COVERAGE_FILE=str(data_file))
    out.append("  running suite under coverage (this is a full test run)...")
    rc, _res = _run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            f"--source={root}",
            "-m",
            "pytest",
            *[str(d) for d in _as_dirs(tests_dir)],
            "-q",
            "--tb=no",
            *pytest_extra.split(),
        ],
        root,
        timeout=1800,
        env=env,
    )
    return data_file, env, rc, False


def _q5_load_cov_json(root, data_file, json_file, env, out):
    """Convert .coverage to JSON and load it; None (with a SKIP note) if unusable."""
    _run(
        [
            sys.executable,
            "-m",
            "coverage",
            "json",
            "-o",
            str(json_file),
            "--data-file",
            str(data_file),
        ],
        root,
        env=env,
    )
    try:
        cov = json.loads(json_file.read_text(encoding="utf-8"))
    except OSError as e:
        out.append(f"  SKIP: could not read coverage json ({e})")
        return None
    except json.JSONDecodeError as e:
        out.append(f"  SKIP: coverage json is malformed: {e}")
        return None
    if not cov.get("files"):
        out.append("  SKIP: coverage json has no file data (empty project?)")
        return None
    return cov


def _q5_flag_never_run(root, tests_dir, cov, findings, counts, out):
    """Flag defs whose body has no executed line in the coverage data."""
    executed = {}
    for fname, fdata in cov.get("files", {}).items():
        executed[Path(root / fname).resolve()] = set(fdata.get("executed_lines", []))

    prod_files, _ = _py_files(root, tests_dir)
    total = never = 0
    flagged = []
    for p in prod_files:
        lines = executed.get(p.resolve())
        for qual, defline, b0, b1 in _def_spans(p):
            total += 1
            ran = bool(lines) and any(
                ln in (lines or set()) for ln in range(b0, b1 + 1)
            )
            if not ran:
                never += 1
                if (b1 - b0 + 1) >= MIN_FLAG_BODY_LINES:
                    flagged.append((p.relative_to(root), defline, qual, b1 - b0 + 1))
    pct = 100.0 * (total - never) / total if total else 100.0
    # Sanity gate. "0 of N defs executed" is never a coverage finding — it means
    # the suite did not actually run (wrong target, collection errors, pytest
    # died). Reporting it as N never-executed defs manufactured thousands of
    # MEDIUMs out of a failed test run. Say what really happened instead.
    if total and never == total:
        out.append(
            f"  SKIP: coverage data shows 0 of {total} defs executed — the "
            f"suite did not run (wrong test target, collection errors, or "
            f"pytest crashed). This is not a coverage result; no findings "
            f"emitted. Check the `suite` audit's S1/S2/S3 output."
        )
        return
    counts["MEDIUM"] += len(flagged)
    out.append(
        f"  {total} defs scanned; {total - never} executed under tests "
        f"({pct:.1f}%); {never} never ran ({len(flagged)} flagged)"
    )
    shown = 0
    for rel, def_ln, qual, size in sorted(flagged, key=lambda x: -x[3]):
        if shown < 25:
            shown += 1
            out.append(f"    {str(rel):44} :{def_ln:<5} {qual}  ({size} lines)")
        findings.append(
            Finding(
                rule_id="Q5",
                severity=Severity.MEDIUM,
                message=f"{qual} never executed",
                file=str(rel),
                line=def_ln,
                source="quality",
            )
        )


def _q5_never_executed(
    root, tests_dir, fast, pytest_extra, shared_cov, findings, counts, out
):
    """Q5: defs whose body never executes under the test suite."""
    out.append("=" * 74)
    out.append("Q5 [MEDIUM] defs whose body NEVER EXECUTES under the suite")
    out.append("=" * 74)
    if fast:
        out.append("  SKIP: --fast")
        out.append("")
        return
    if importlib.util.find_spec("coverage") is None:
        out.append("  SKIP: coverage not installed — pip install 'audit-test[python]'")
        out.append("")
        return
    tmp = Path(tempfile.mkdtemp(prefix="audit_q5_"))
    # Byte-fingerprint of all source + test files: identical bytes ⇒
    # identical coverage, so a cached .coverage can stand in for a rerun.
    cache_key = _q5_fingerprint(root, tests_dir, pytest_extra)
    data_file, env, rc, cache_hit = _q5_obtain_coverage(
        root, tests_dir, pytest_extra, shared_cov, tmp, cache_key, out
    )
    # Persist a freshly produced coverage file (from either the shared
    # suite run or this mode's own run) so the next quality-only run is
    # instant while the source is unchanged.
    if data_file is None:  # capped out; _q5_obtain_coverage already explained
        out.append("")
        return
    if not cache_hit and data_file.exists() and data_file.stat().st_size > 0:
        _q5_cache_save(root, cache_key, data_file)
    if not data_file.exists():
        reason = f"coverage run exit={rc}" if rc != 0 else "no .coverage file produced"
        out.append(f"  SKIP: {reason} — did pytest crash or have no tests?")
        out.append("")
        return
    cov = _q5_load_cov_json(root, data_file, tmp / "cov.json", env, out)
    if cov is not None:
        _q5_flag_never_run(root, tests_dir, cov, findings, counts, out)
    out.append("")


def _q6_docstrings(root, prod, findings, counts, out):
    """Q6: docstring coverage over public defs and classes."""
    out.append("=" * 74)
    out.append(f"Q6 [MEDIUM] docstring coverage (< {DOC_THRESHOLD_PCT}% fails)")
    out.append("=" * 74)
    have = need = 0
    worst: dict = {}
    for p in prod:
        _txt, tree, _err = read_and_parse(p)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = node.name
                if name.startswith("_") and name != "__init__":
                    continue
                need += 1
                if ast.get_docstring(node):
                    have += 1
                else:
                    worst.setdefault(p.relative_to(root), 0)
                    worst[p.relative_to(root)] += 1
    pct = 100.0 * have / need if need else 100.0
    ok = pct >= DOC_THRESHOLD_PCT
    if not ok:
        counts["MEDIUM"] += need - have
    out.append(
        f"  {have}/{need} public defs+classes documented ({pct:.1f}%) - "
        f"{'PASS' if ok else 'FAIL'}"
    )
    if not ok:
        for rel, n in sorted(worst.items(), key=lambda kv: -kv[1])[:10]:
            out.append(f"    {n:4} undocumented in {rel}")
            findings.append(
                Finding(
                    rule_id="Q6",
                    severity=Severity.MEDIUM,
                    message=f"{n} undocumented in {rel}",
                    source="quality",
                )
            )
    out.append("")


def _q7_test_hygiene(root, tests_dir, findings, counts, out):
    """Q7: flaky-test patterns — time.sleep() and reasonless skips."""
    out.append("=" * 74)
    hygiene_findings = []
    test_py = sorted(
        {p for d in _as_dirs(tests_dir) if d.is_dir() for p in d.rglob("*.py")}
    )
    for p in test_py:
        if any(part in EXCLUDE_DIRS for part in p.parts):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if (
                    isinstance(fn, ast.Attribute)
                    and fn.attr == "sleep"
                    and isinstance(fn.value, ast.Name)
                    and fn.value.id == "time"
                ):
                    hygiene_findings.append(
                        (p, node.lineno, "time.sleep() in a test - flaky AND slow")
                    )
                if (
                    isinstance(fn, ast.Attribute)
                    and fn.attr == "skip"
                    and not node.args
                    and not node.keywords
                ):
                    hygiene_findings.append(
                        (p, node.lineno, "skip with NO reason - rots silently")
                    )
    out.append(f"Q7 [MEDIUM] test hygiene - {len(hygiene_findings)} finding(s)")
    out.append("=" * 74)
    counts["MEDIUM"] += len(hygiene_findings)
    for p, h_ln, msg in hygiene_findings[:20]:
        out.append(f"  {p.relative_to(root)}:{h_ln}  {msg}")
        findings.append(
            Finding(
                rule_id="Q7",
                severity=Severity.MEDIUM,
                message=msg,
                file=str(p.relative_to(root)),
                line=h_ln,
                source="quality",
            )
        )
    out.append("")


def _q8_mutation(target_root, root, mutation, counts, out):
    """Q8: mutation testing (opt-in; slow)."""
    out.append("=" * 74)
    out.append("Q8 [INFO] mutation testing")
    out.append("=" * 74)
    tool = _tool("mutmut", target_root)
    if not tool:
        out.append("  SKIP: mutmut not installed")
    elif not mutation:
        out.append("  SKIP: pass --mutation to run (slow)")
    else:
        rc, res = _run(
            tool.split() + ["run", "--paths-to-mutate", "."], root, timeout=3600
        )
        killed = len(re.findall(r"killed", res, re.IGNORECASE))
        survived = len(re.findall(r"survived", res, re.IGNORECASE))
        out.append(f"  killed: {killed}   survived: {survived}")
        counts["INFO"] += survived
    out.append("")


def run_tools(
    target_root: Path,
    fast: bool = False,
    strict_mypy: bool = False,
    tests: str | None = None,
) -> dict:
    """Coverage-free phase of the quality audit: Q0 + the Q1-Q4 tool pool +
    Q6/Q7/Q9. None of these need the test suite's coverage data, so the
    runner can execute this while the background suite is still running and
    keep only Q5/Q8 (see :func:`finish`) for the post-suite tail.

    Returns the partial state :func:`finish` consumes. Output/finding order
    is preserved exactly: Q6/Q7/Q9 go to a separate tail buffer that finish()
    splices AFTER Q5/Q8, matching the historical single-pass layout.
    """
    force_utf8_streams()

    root = target_root.resolve()
    # The project's own pytest `testpaths` decides where the tests are; the
    # explicit --tests flag overrides it; `tests/` is only the last resort.
    tests_dir = discover_test_dirs(root, tests)
    counts = {"HIGH": 0, "MEDIUM": 0, "INFO": 0}
    prod, test_files = _py_files(root, tests_dir)
    where = ", ".join(str(_rel(root, d)) for d in tests_dir)
    pre_out: list[str] = [
        f"scanned root: {root} ({len(prod)} prod files, {len(test_files)} test files)",
        f"test paths: {where}",
        "",
    ]
    pre_findings: list[Finding] = []

    _q0_syntax(root, prod, test_files, pre_findings, counts, pre_out)

    # Run independent external tools in parallel (black, ruff, mypy, CVE).
    # Each tool writes to its own isolated buffer to avoid jumbled output.
    # Merged in deterministic order after all complete.
    from concurrent.futures import ThreadPoolExecutor

    def _run_tool(fn, *args):
        """Run a Q-function with isolated output buffers."""
        local_findings = []
        local_counts = {"HIGH": 0, "MEDIUM": 0, "INFO": 0}
        local_out = []
        fn(*args, local_findings, local_counts, local_out)
        return local_findings, local_counts, local_out

    tool_jobs = [
        (_q1_black, target_root, root, False),
        (_q2_ruff, target_root, root, False),
    ]
    if not fast:
        tool_jobs.extend(
            [
                (_q3_mypy, target_root, root, strict_mypy),
                (_q4_cves, target_root, root),
            ]
        )

    # Submit all, collect results, merge in submission order
    with ThreadPoolExecutor(max_workers=len(tool_jobs)) as ex:
        job_futures = [(fn, ex.submit(_run_tool, fn, *args)) for fn, *args in tool_jobs]
        for fn, fut in job_futures:
            loc_find, loc_cnt, loc_out = fut.result()
            pre_findings.extend(loc_find)
            for k in counts:
                counts[k] += loc_cnt[k]
            pre_out.extend(loc_out)

    tail_out: list[str] = []
    tail_findings: list[Finding] = []
    _q6_docstrings(root, prod, tail_findings, counts, tail_out)
    _q7_test_hygiene(root, tests_dir, tail_findings, counts, tail_out)
    _q9_scalene(target_root, root, tail_findings, counts, tail_out)

    return {
        "target_root": target_root,
        "root": root,
        "tests_dir": tests_dir,
        "fast": fast,
        "counts": counts,
        "pre_out": pre_out,
        "pre_findings": pre_findings,
        "tail_out": tail_out,
        "tail_findings": tail_findings,
    }


def finish(
    partial: dict,
    mutation: bool = False,
    pytest_extra: str = "-p no:logfire",
    shared_cov: Path | None = None,
) -> AuditResult:
    """Post-suite phase: Q5 (needs coverage) + Q8, then summary/verdict."""
    counts = partial["counts"]
    mid_out: list[str] = []
    mid_findings: list[Finding] = []
    if not partial["fast"]:
        _q5_never_executed(
            partial["root"],
            partial["tests_dir"],
            partial["fast"],
            pytest_extra,
            shared_cov,
            mid_findings,
            counts,
            mid_out,
        )
        _q8_mutation(partial["target_root"], partial["root"], mutation, counts, mid_out)

    stdout_lines = partial["pre_out"] + mid_out + partial["tail_out"]
    findings = partial["pre_findings"] + mid_findings + partial["tail_findings"]

    stdout_lines.append("=" * 74)
    stdout_lines.append(
        f"SUMMARY  HIGH: {counts['HIGH']}   MEDIUM: {counts['MEDIUM']}   "
        f"INFO: {counts['INFO']}   suppressed: 0"
    )

    status = _verdict(counts, stdout_lines)

    return AuditResult(
        audit_id="quality",
        status=status,
        findings=findings,
        high=counts["HIGH"],
        medium=counts["MEDIUM"],
        info=counts["INFO"],
        stdout="\n".join(stdout_lines),
        completed=True,
    )


def _verdict(counts: dict, lines: list[str]) -> AuditStatus:
    """The overall status; nothing found by tools that never ran is a SKIP."""
    if counts["HIGH"]:
        return AuditStatus.FAIL
    if counts["MEDIUM"] or counts["INFO"]:
        return AuditStatus.WARN
    gone = missing_packages("python")
    if gone:
        lines.insert(0, f"SKIP: {', '.join(gone)} missing")
        return AuditStatus.SKIP
    return AuditStatus.PASS


def run(
    target_root: Path,
    fast: bool = False,
    strict_mypy: bool = False,
    mutation: bool = False,
    strict: bool = True,
    tests: str | None = None,
    pytest_extra: str = "-p no:logfire",
    fix: bool = False,
    shared_cov: Path | None = None,
) -> AuditResult:
    """Run quality audit against a target project.

    shared_cov: coverage data file already produced by the suite audit's run.
    When present and non-empty, Q5 reuses it instead of running the whole test
    suite a second time under coverage."""
    if fix:
        # `f` = fix FIRST, verify after. Black runs immediately, then
        # ruff --fix (that order — format, then lint-fix); ruff's fix
        # branch re-checks for unfixable leftovers, and Q0 then proves
        # every file still parses. The analysis gates (Q3-Q9) never run
        # in fix mode — fixing is not auditing.
        findings: list[Finding] = []
        stdout_lines: list[str] = []
        force_utf8_streams()
        root = target_root.resolve()
        tests_dir = discover_test_dirs(root, tests)
        counts = {"HIGH": 0, "MEDIUM": 0, "INFO": 0}
        prod, test_files = _py_files(root, tests_dir)
        stdout_lines.append(
            f"scanned root: {root} "
            f"({len(prod)} prod files, {len(test_files)} test files)"
        )
        stdout_lines.append("")
        _q1_black(target_root, root, True, findings, counts, stdout_lines)
        _q2_ruff(target_root, root, True, findings, counts, stdout_lines)
        stdout_lines.append("=" * 74)
        stdout_lines.append(
            f"SUMMARY  HIGH: {counts['HIGH']}   MEDIUM: {counts['MEDIUM']}   "
            f"INFO: {counts['INFO']}   suppressed: 0"
        )
        status = _verdict(counts, stdout_lines)
        return AuditResult(
            audit_id="quality",
            status=status,
            findings=findings,
            high=counts["HIGH"],
            medium=counts["MEDIUM"],
            info=counts["INFO"],
            stdout="\n".join(stdout_lines),
            completed=True,
        )

    partial = run_tools(target_root, fast=fast, strict_mypy=strict_mypy, tests=tests)
    return finish(
        partial, mutation=mutation, pytest_extra=pytest_extra, shared_cov=shared_cov
    )


if __name__ == "__main__":
    ap = _argparse.ArgumentParser()
    ap.add_argument("--path", default=None, help="repo root")
    ap.add_argument("--tests", default=None)
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--strict-mypy", action="store_true")
    ap.add_argument("--mutation", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--pytest-extra", default="-p no:logfire")
    args = ap.parse_args()

    root = Path(args.path).resolve() if args.path else Path.cwd()
    result = run(
        root,
        fast=args.fast,
        strict_mypy=args.strict_mypy,
        mutation=args.mutation,
        strict=args.strict,
        tests=args.tests,
        pytest_extra=args.pytest_extra,
    )
    print(result.stdout)
    if args.strict and result.high:
        raise SystemExit(1)


def _q9_scalene(target_root, root, findings, counts, out):
    """Q9: Scalene CPU/memory profiler — bottleneck detection at runtime.

    Checks whether scalene is installed and available. When present,
    reports version and usage instructions. The full profiling run is
    wired to the `audit-test bottle` command (also `bottleneck` / `B`),
    which combines the static BOTTLE1/BOTTLE2 scan with scalene hotspots.
    """
    tool = _tool("scalene", target_root)
    out.append("=" * 74)
    out.append("Q9 [MEDIUM] Scalene bottleneck profiler")
    out.append("=" * 74)
    if not tool:
        out.append("  SKIP: scalene not installed (pip install scalene)")
        out.append("")
        return

    # Version via package metadata: `scalene --version` imports scalene's
    # full stack (~10s on Windows) and can outlive a 10s subprocess timeout.
    try:
        ver_line = f"Scalene version {importlib.metadata.version('scalene')}"
    except importlib.metadata.PackageNotFoundError:
        # External binary (found via PATH, not this interpreter) — launch it.
        rc, ver = _run(tool.split() + ["--version"], root, timeout=30)
        if rc != 0:
            out.append(f"  SKIP: scalene failed to launch (exit {rc})")
            out.append("")
            return
        ver_line = ver.strip().split("\n")[0] if ver.strip() else "unknown"
    out.append(f"  scalene: {ver_line}")
    out.append("  Scalene is available for runtime bottleneck profiling.")
    out.append("  Run:  audit-test bottle app.py     (script hotspots)")
    out.append("        audit-test bottle tests      (pytest suite hotspots)")
    out.append("")
