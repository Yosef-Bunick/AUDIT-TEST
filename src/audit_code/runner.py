"""Runner — orchestrates the full audit suite.

Order:
  1. Language detection (adapters), filtered by [audit].languages config.
  2. Per-language syntax audits — real checks or honest SKIPs.
  3. Native test suites for non-Python languages (default/full modes).
  4. The five Python deep audits (wiring/phd/runtime/suite/quality) —
     only when Python was detected.
  5. Optional --profile checks.
"""

import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from audit_code import (
    deps,
    encoding_check,
    phd,
    polyglot,
    quality,
    runtime,
    suite,
    wiring,
)
from audit_code.adapters import discover
from audit_code.adapters.base import run_tool, which
from audit_code.audit_shared import force_utf8_streams
from audit_code.config import EXCLUDE_DIRS, FULL_SUITE_TIMEOUT
from audit_code.models import AuditResult, AuditStatus
from audit_code.profiles import load as profile_load

# Native linters keyed by the adapter language that triggers them. Dispatched
# only when that language is actually detected (or the linter is named
# explicitly) — running eslint on a Python-only repo is noise, not coverage.
LANGUAGE_LINTERS: dict[str, list[tuple[str, str]]] = {
    "javascript": [("eslint", "ESLint"), ("prettier", "Prettier")],
    "java": [("checkstyle", "Checkstyle"), ("pmd", "PMD")],
    "go": [("go-vet", "go vet"), ("golangci-lint", "golangci-lint")],
    "rust": [("clippy", "cargo clippy"), ("rustfmt", "rustfmt")],
    "csharp": [("dotnet-format", "dotnet format")],
    "cpp": [("clang-tidy", "clang-tidy"), ("cppcheck", "cppcheck")],
    "html": [("htmlhint", "HTMLHint"), ("stylelint", "Stylelint")],
    "php": [("phpstan", "PHPStan")],
    "ruby": [("rubocop", "RuboCop")],
    "swift": [("swiftlint", "SwiftLint")],
    "kotlin": [("detekt", "detekt")],
    "dart": [("dart-analyze", "dart analyze")],
    "scala": [("scalafix", "Scalafix")],
    "elixir": [("credo", "Credo")],
    "zig": [("zig-fmt", "zig fmt")],
    "lua": [("luacheck", "Luacheck")],
    "haskell": [("hlint", "HLint")],
    "ocaml": [
        ("ocamlformat", "ocamlformat (dune @fmt)"),
        ("opam-osv", "opam dependency CVE scan (OSV)"),
        ("opam-deps", "dune libraries missing from *.opam depends"),
        ("ocaml-coverage", "OCaml functions never run (bisect_ppx)"),
    ],
}


def run_suite(
    target_root: Path,
    mode: str = "default",
    fix: bool = False,
    profile: str = "",
    config: dict | None = None,
    severity: str | None = "HIGH",
    verbose: bool = False,
    modules: set[str] | None = None,
    fast: bool = False,
    req: bool = False,
) -> list[AuditResult]:
    """Run the full audit suite against a target project.

    modules: if set, only run these checks. Values: syntax, wiring, phd,
             runtime, suite, quality, tests. None = all (mode logic).
    """
    # Status glyphs (✓ ✗ ☠) below crash a cp1252 stdout with UnicodeEncodeError.
    # The CLI forces UTF-8, but a direct/library caller may not — do it here too
    # so any entry into the runner is safe. Idempotent; guarded for capture bufs.
    force_utf8_streams()

    # Enforce the -h/-m severity floor uniformly. Historically only the
    # Python phd audit honoured it — polyglot, quality and the standalone
    # linters reported MEDIUM/INFO even in the default HIGH-only mode.
    # _run_step applies it to every result so the live lines, the summary
    # table and the JSON/SARIF reports all tell the same story.
    global _SEVERITY_FLOOR
    _SEVERITY_FLOOR = severity

    results: list[AuditResult] = []
    start = time.monotonic()

    adapters = discover(target_root)
    wanted = [
        str(lang).lower()
        for lang in ((config or {}).get("audit", {}).get("languages") or [])
    ]
    if wanted and "auto" not in wanted:
        adapters = [a for a in adapters if a.language in wanted]

    # Portable semantic-audit languages (detected by extension, no adapter
    # required). Filtered by the same [audit].languages allow-list.
    poly_detected = polyglot.detect(target_root)
    if wanted and "auto" not in wanted:
        poly_detected = {k: v for k, v in poly_detected.items() if k in wanted}

    all_langs = {a.language for a in adapters} | set(poly_detected)
    print("  languages: " + (", ".join(sorted(all_langs)) or "none detected"))

    # Start suite in background immediately so it overlaps with everything.
    # Dedup: `suite` and `quality` both run the whole test suite (quality's
    # Q5 under coverage). When quality will also run, instrument this one
    # background run with coverage so quality can reuse the data instead of
    # running the suite a second time — quality must then WAIT for this
    # future before checking shared_cov (see the `quality` branch below);
    # it completes long after wiring/phd/runtime, so a same-time check
    # without waiting would always find shared_cov missing.
    suite_bg = None
    cov_tmp = None
    shared_cov = None
    python_detected = any(a.language == "python" for a in adapters)
    if python_detected and (modules is None or "suite" in modules):
        if mode != "min" and not fast and not fix:
            if modules is None or "quality" in modules:
                cov_tmp = Path(tempfile.mkdtemp(prefix="audit_shared_cov_"))
                shared_cov = cov_tmp / ".coverage"
            suite_bg = ThreadPoolExecutor(max_workers=1)
            suite_bg_future = suite_bg.submit(
                _run_one_module,
                target_root,
                "suite",
                mode,
                fix,
                severity,
                fast,
                shared_cov,
                req=req,
            )
            print(
                "  [suite           ] running test suite in background...", flush=True
            )

    # Python deep-audit module list + background submissions — computed and
    # submitted EARLY so the subprocess-bound modules (semgrep is the long
    # pole) and quality's coverage-free phase start at t~0 instead of after
    # the serialized encoding/syntax/polyglot chain (~16s on a large repo).
    # Gated on `not fix`: in fix mode black/ruff mutate files and must not
    # race the syntax/polyglot reads — fix keeps the late submission below.
    BG_MODULES = {"lint", "black", "semgrep", "bandit", "deps"}
    audit_modules: list[tuple[str, str]] = []
    bg_futures: list = []
    bg_executor = None
    quality_tools_future = None
    if python_detected:
        all_audits = [
            ("wiring", "Is it connected?"),
            ("phd", "Does it meet the bar?"),
            ("runtime", "Will it hang or crash?"),
            ("suite", "Is the test suite healthy?"),
            ("quality", "External gates + execution proof"),
            ("lint", "ruff lint"),
            ("black", "black format"),
            ("semgrep", "semgrep security scan"),
            ("bandit", "bandit security scan"),
            ("deps", "Dependency scanner"),
        ]
        fast_audits = [
            ("wiring", "Is it connected?"),
            ("phd", "Does it meet the bar?"),
            ("quality", "External gates (fast checks only)"),
            ("deps", "Dependency scanner"),
        ]
        if modules is not None:
            # User picked specific modules — run exactly those
            audit_modules = [(n, d) for n, d in all_audits if n in modules]
        elif mode == "min":
            audit_modules = fast_audits
        else:
            audit_modules = all_audits
        if fix:
            # Honest banner: in fix mode quality is black+ruff --fix, not audits
            audit_modules = [
                (n, "black + ruff --fix, then verify" if n == "quality" else d)
                for n, d in audit_modules
            ]
        else:
            bg_executor = ThreadPoolExecutor(max_workers=len(BG_MODULES) + 1)
            for mn, _desc in audit_modules:
                if mn in BG_MODULES:
                    bg_futures.append(
                        (
                            mn,
                            bg_executor.submit(
                                _run_one_module,
                                target_root,
                                mn,
                                mode,
                                fix,
                                severity,
                                fast,
                                shared_cov,
                                req=req,
                            ),
                        )
                    )
            if any(mn == "quality" for mn, _d in audit_modules):
                # coverage-free half of quality (Q0-Q4, Q6/Q7/Q9) runs now;
                # only Q5/Q8 (quality.finish) must wait for the suite
                quality_tools_future = bg_executor.submit(
                    quality.run_tools,
                    target_root,
                    fast=(mode == "min" or fast),
                )

    # 0. Universal source-encoding check (language-agnostic; honours the target's
    #    #encoding, default utf-8). Runs on default/full; skipped in `min` and
    #    when a narrower module set that omits it is requested.
    if modules is None or "encoding" in modules:
        _run_step(
            results,
            "encoding",
            "Source encoding",
            lambda: encoding_check.run(target_root),
        )

    # 1. Per-language syntax audits (skip if modules set and syntax/python not requested)
    if modules is None or "syntax" in modules or "python" in modules:
        for adapter in adapters:
            # --python: only run python syntax, skip everything else
            if modules is not None and "syntax" not in modules and "python" in modules:
                if adapter.language != "python":
                    continue
            _run_step(
                results,
                adapter.audit_id(),
                f"{adapter.language} syntax",
                lambda a=adapter: a.syntax_check(target_root),
            )

    # 2. Native test suites for non-Python (Python's `suite` audit covers it)
    if mode != "min" and (modules is None or "tests" in modules):
        for adapter in adapters:
            if adapter.language == "python":
                continue
            cmd = adapter.test_command(target_root)
            if not cmd:
                continue
            _run_step(
                results,
                f"{adapter.language}-tests",
                f"{adapter.language} test suite",
                lambda c=cmd, lang=adapter.language: _run_test_suite(
                    target_root, lang, c
                ),
            )

    # 2.5 Native linters for the detected languages. A language linter is
    #     gated on its language being present — the SAME rule whether the run
    #     is bare `audit-test`, `-s <mod>`, or an explicit module list. `modules`
    #     only narrows WHICH detected-language linters run; it never bypasses
    #     detection (otherwise `-s quality`, whose module set is "everything but
    #     quality", would fire clippy/eslint on a Python-only repo).
    detected_langs = {a.language for a in adapters}
    for lang, linters in LANGUAGE_LINTERS.items():
        if lang not in detected_langs:
            continue
        for module_name, desc in linters:
            if modules is None:
                if mode == "min":
                    continue
            elif module_name not in modules:
                continue
            _run_step(
                results,
                module_name,
                desc,
                lambda m=module_name: _run_one_module(
                    target_root, m, mode, fix, severity, fast
                ),
            )

    # 2.55 MegaLinter (multi-language meta-linter). Never auto-dispatched —
    #      Docker-based and slow — so it runs only when named explicitly.
    # 2.56 OCaml mutation testing (Q8's counterpart): one `dune test` per
    #      mutant, so opt-in only — runs when named, like MegaLinter.
    if modules is not None and "ocaml-mutation" in modules:
        _run_step(
            results,
            "ocaml-mutation",
            "OCaml mutation testing (opt-in)",
            lambda: _run_one_module(
                target_root, "ocaml-mutation", mode, fix, severity, fast
            ),
        )

    if modules is not None and "megalinter" in modules:
        _run_step(
            results,
            "megalinter",
            "MegaLinter meta-lint",
            lambda: _run_one_module(
                target_root, "megalinter", mode, fix, severity, fast
            ),
        )

    # 2.6 Portable semantic audits (wiring / phd / runtime) for every detected
    #     non-Python language, via the dependency-free polyglot engine. Detection
    #     is by file extension (its own tree walk), so a language needs no full
    #     adapter to be scanned. Same module gating as the Python deep audits
    #     below; `min` drops runtime. The `[audit].languages` filter still applies.
    for lang in sorted(poly_detected):
        sem_files = poly_detected[lang]
        for kind in ("wiring", "phd", "runtime"):
            if modules is not None and kind not in modules:
                continue
            if modules is None and mode == "min" and kind == "runtime":
                continue
            _run_step(
                results,
                f"{lang}-{kind}",
                f"{lang} {kind}",
                lambda k=kind, lg=lang, fs=sem_files: polyglot.run(
                    k, target_root, lg, fs
                ),
            )

    # 3. Python deep audits (module list + background submissions were
    #    computed/hoisted above, before the serialized syntax/polyglot chain)
    if python_detected and audit_modules:
        try:
            if fix and bg_executor is None:
                # fix mode: submit BG modules only now — black/ruff mutate
                # files and must not race the earlier read-only sections
                bg_executor = ThreadPoolExecutor(max_workers=len(BG_MODULES))
                for mn, _desc in audit_modules:
                    if mn in BG_MODULES:
                        bg_futures.append(
                            (
                                mn,
                                bg_executor.submit(
                                    _run_one_module,
                                    target_root,
                                    mn,
                                    mode,
                                    fix,
                                    severity,
                                    fast,
                                    shared_cov,
                                    req=req,
                                ),
                            )
                        )

            for module_name, description in audit_modules:
                if module_name == "suite" and suite_bg is not None:
                    continue  # running in background
                if module_name in BG_MODULES:
                    continue  # running in background, collect later
                if module_name == "quality":
                    continue  # run last — needs suite's coverage data (see below)
                _run_step(
                    results,
                    module_name,
                    description,
                    lambda m=module_name: _run_one_module(
                        target_root, m, mode, fix, severity, fast, shared_cov, req=req
                    ),
                )

            # Collect background subprocess results
            for mn, fut in bg_futures:
                r = fut.result()
                r.duration_seconds = 0
                _apply_severity_floor(r, severity)
                results.append(r)
                sc = _status_char(r.status)
                dl = _detail_line(r)
                print(f"  [{sc}] {mn:16} {dl}")
            if bg_executor is not None:
                bg_executor.shutdown(wait=False)

            # `quality` runs last: Q5 needs the background suite's coverage
            # run, which by now has had the whole rest of the audit to
            # finish in, so there's nothing to gain by running quality any
            # earlier — block for suite here instead of paying for a second
            # full coverage run inside quality itself.
            quality_entry = next(
                (item for item in audit_modules if item[0] == "quality"), None
            )
            if quality_entry is not None:
                if shared_cov is not None and suite_bg is not None:
                    print(
                        "  [quality         ] waiting on background suite run "
                        "for coverage data...",
                        flush=True,
                    )
                    suite_result = suite_bg_future.result()
                    suite_result.duration_seconds = 0
                    results.append(suite_result)
                    sc = _status_char(suite_result.status)
                    print(f"  [{sc}] {'suite':16} {_detail_line(suite_result)}")
                    suite_bg.shutdown(wait=False)
                    suite_bg = None  # collected — skip the later pickup below
                if quality_tools_future is not None:
                    # tools half already ran in the background — only the
                    # coverage-dependent tail (Q5/Q8 + verdict) runs here
                    _run_step(
                        results,
                        "quality",
                        quality_entry[1],
                        lambda: quality.finish(
                            quality_tools_future.result(), shared_cov=shared_cov
                        ),
                    )
                else:
                    _run_step(
                        results,
                        "quality",
                        quality_entry[1],
                        lambda: _run_one_module(
                            target_root,
                            "quality",
                            mode,
                            fix,
                            severity,
                            fast,
                            shared_cov,
                            req=req,
                        ),
                    )
        finally:
            if cov_tmp is not None:
                shutil.rmtree(cov_tmp, ignore_errors=True)
    elif modules is None or any(
        m in modules for m in ("wiring", "phd", "runtime", "suite", "quality", "deps")
    ):
        skip = AuditResult(
            audit_id="python-audits",
            status=AuditStatus.SKIP,
            stdout=(
                "no Python detected — wiring/phd/runtime/suite/quality/deps "
                "audits skipped"
            ),
        )
        results.append(skip)
        print(f"  [-] {'python-audits':16} {_detail_line(skip)}")

    # 4. Optional profile
    if profile:
        profile_fn = profile_load(profile)
        if profile_fn is None:
            err = AuditResult(
                audit_id=f"profile-{profile}",
                status=AuditStatus.ERROR,
                stderr=f"unknown profile: {profile}",
            )
            results.append(err)
            print(f"  [!] {f'profile-{profile}':16} {_detail_line(err)}")
        else:
            _run_step(
                results,
                f"profile-{profile}",
                f"profile checks: {profile}",
                lambda: profile_fn(target_root),
            )

    total = round(time.monotonic() - start, 1)

    # Collect background suite result
    if suite_bg is not None:
        suite_result = suite_bg_future.result()
        suite_result.duration_seconds = 0
        _apply_severity_floor(suite_result, severity)
        results.append(suite_result)
        suite_bg.shutdown(wait=False)

    # Print summary
    print()
    print("=" * 60)
    print("AUDIT RESULTS")
    print("=" * 60)
    for r in results:
        print(f"  [{r.status.value:5}] {r.audit_id:16} {_detail_line(r)}")
    print("=" * 60)
    print(f"Total: {total}s   mode: {mode}")

    if mode == "full" or verbose:
        for r in results:
            if r.stdout:
                print(f"\n{'#' * 74}\n# {r.audit_id}\n{'#' * 74}")
                print(r.stdout)

    return results


# Set by run_suite; read by _run_step so every step's result is floored
# before its live progress line prints.
_SEVERITY_FLOOR: str | None = None


def _apply_severity_floor(result: AuditResult, severity: str | None) -> None:
    """Drop findings/counts below the requested floor ("HIGH" or "MEDIUM").

    Full stdout detail is kept — only the structured counts, findings and the
    PASS/WARN verdict are trimmed. FAIL/CRASH/ERROR/SKIP are never upgraded.
    """
    drop = {"HIGH": ("MEDIUM", "INFO"), "MEDIUM": ("INFO",)}.get(severity or "")
    if not drop:
        return
    result.findings = [f for f in result.findings if f.severity.value not in drop]
    if "MEDIUM" in drop:
        result.medium = 0
    result.info = 0
    if (
        result.status == AuditStatus.WARN
        and not (result.high or result.medium or result.info)
        and not result.findings
    ):
        result.status = AuditStatus.PASS


def _run_step(results: list, audit_id: str, description: str, fn) -> None:
    """Run one audit step with timing, crash capture, and progress output."""
    progress = f"  [{audit_id:16}] {description} ... "
    print(progress, end="", flush=True)
    step_start = time.monotonic()
    try:
        result = fn()
    except Exception:
        import traceback

        # full traceback: an intermittent CRASH must diagnose itself — the
        # summary detail line shows only the last line (the exception), the
        # stored stderr keeps the whole stack for verbose/JSON output
        result = AuditResult(
            audit_id=audit_id,
            status=AuditStatus.CRASH,
            stderr=traceback.format_exc().strip(),
        )
    result.duration_seconds = round(time.monotonic() - step_start, 1)
    _apply_severity_floor(result, _SEVERITY_FLOOR)
    results.append(result)
    line = f"  [{_status_char(result.status)}] {audit_id:16} {_detail_line(result)}"
    print(f"\r{line}{' ' * max(0, len(progress) - len(line))}")


def _run_test_suite(target_root: Path, language: str, cmd: list) -> AuditResult:
    """Execute a non-Python language's native test suite."""
    exe = cmd[0]
    if not which(exe) and not Path(exe).exists():
        return AuditResult(
            audit_id=f"{language}-tests",
            status=AuditStatus.SKIP,
            stdout=f"test runner not found: {exe}",
            tool_missing=True,
        )
    rc, out, err = run_tool(cmd, target_root, timeout=FULL_SUITE_TIMEOUT)
    tail = "\n".join(((out + "\n" + err).strip()).splitlines()[-30:])
    if rc == -1:
        status = AuditStatus.FAIL
        tail = f"[timed out after {FULL_SUITE_TIMEOUT}s]\n" + tail
    elif rc == -2:
        status = AuditStatus.SKIP
    else:
        status = AuditStatus.PASS if rc == 0 else AuditStatus.FAIL
    return AuditResult(
        audit_id=f"{language}-tests",
        status=status,
        stdout=f"$ {' '.join(str(c) for c in cmd)}\n{tail}",
        high=1 if status == AuditStatus.FAIL else 0,
    )


def _run_one_module(
    target_root: Path,
    module_name: str,
    mode: str,
    fix: bool = False,
    severity: str | None = "HIGH",
    fast: bool = False,
    shared_cov: Path | None = None,
    req: bool = False,
) -> AuditResult:
    """Run one Python audit module via direct import."""

    module_map = {
        "wiring": wiring,
        "phd": phd,
        "runtime": runtime,
        "suite": suite,
        "quality": quality,
        "deps": deps,
    }

    # standalone tools
    if module_name in ("lint", "black"):
        return _run_standalone_tool(target_root, module_name, fix)

    # integrations (semgrep, bandit, eslint, prettier, etc.)
    from audit_code.integrations import INTEGRATIONS

    if module_name in INTEGRATIONS:
        return INTEGRATIONS[module_name].run(target_root)

    mod = module_map.get(module_name)
    run_fn = getattr(mod, "run", None)
    if run_fn is None:
        return AuditResult(
            audit_id=module_name,
            status=AuditStatus.ERROR,
            stderr=f"Module {module_name} has no run() function",
        )

    kwargs: dict[str, object] = {}
    if module_name == "quality" and (mode == "min" or fast):
        kwargs["fast"] = True  # skip coverage
    if module_name == "quality" and fix:
        kwargs["fix"] = True
    if module_name == "quality" and shared_cov is not None:
        kwargs["shared_cov"] = shared_cov  # reuse suite's coverage run
    if module_name == "suite" and shared_cov is not None:
        kwargs["cov_file"] = shared_cov  # instrument the one shared run
    if module_name == "phd":
        kwargs["severity"] = severity
    if module_name == "deps":
        kwargs["req"] = req

    return run_fn(target_root, **kwargs)


def _run_standalone_tool(target_root: Path, tool: str, fix: bool) -> AuditResult:
    """Run black or ruff as a standalone tool."""

    exe_name = "ruff" if tool == "lint" else "black"
    exe = shutil.which(exe_name)
    if not exe:
        return AuditResult(
            audit_id=tool,
            status=AuditStatus.SKIP,
            stdout=f"{exe_name} not installed (pip install {exe_name})",
        )

    if tool == "black":
        # Same exclusions as quality's Q1 — otherwise `b` flags vendored
        # files (node_modules etc.) that `f`/`q` correctly skip.
        excl = "|".join(re.escape(d) for d in sorted(EXCLUDE_DIRS))
        cmd = [exe, ".", "--extend-exclude", excl]
        if not fix:
            cmd.insert(1, "--check")
    else:  # lint (ruff)
        cmd = [
            exe,
            "check",
            ".",
            "--select",
            "E,F,W,I,B,S",
            "--ignore",
            "S101,S105,S110,S112,S603,S607,B007,B023,B905,E501",
        ]
        if fix:
            cmd.append("--fix")

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(target_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return AuditResult(
            audit_id=tool, status=AuditStatus.CRASH, stderr="timed out after 120s"
        )

    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    status = AuditStatus.PASS if proc.returncode == 0 else AuditStatus.FAIL
    return AuditResult(
        audit_id=tool,
        status=status,
        stdout=out.strip(),
        high=0 if status == AuditStatus.PASS else 1,
    )


def _status_char(status: AuditStatus) -> str:
    chars = {
        AuditStatus.PASS: "✓",
        AuditStatus.WARN: "△",
        AuditStatus.FAIL: "✗",
        AuditStatus.CRASH: "☠",
        AuditStatus.ERROR: "!",
        AuditStatus.SKIP: "-",
    }
    return chars.get(status, "?")


def _detail_line(result: AuditResult) -> str:
    if result.status == AuditStatus.CRASH:
        msg = (result.stderr.strip().splitlines() or ["no output"])[-1]
        return msg[:80]
    if result.status == AuditStatus.ERROR:
        return result.stderr[:80]
    if result.status == AuditStatus.SKIP:
        reason = (result.stdout.strip().splitlines() or ["skipped"])[0]
        if reason.upper().startswith("SKIP:"):
            reason = reason[5:].lstrip()
        return f"SKIP: {reason}"[:80]
    if result.status == AuditStatus.PASS:
        return "clean"
    parts = []
    if result.high:
        parts.append(f"{result.high} HIGH")
    if result.medium:
        parts.append(f"{result.medium} MEDIUM")
    if result.info:
        parts.append(f"{result.info} INFO")
    return ", ".join(parts) if parts else "clean"
