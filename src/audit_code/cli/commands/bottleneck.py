"""`bottleneck` - where a project spends its time."""

import json
import sys
from pathlib import Path

from audit_code.cli.args import _emit, _split_path_json
from audit_code.core.models import EXIT_FAIL, EXIT_PASS
from audit_code.core.project import find_target_root
from audit_code.engines.extras import warn_missing


def _bottleneck_static(target: Path) -> dict:
    """Run the phd audit in-process, keep only BOTTLE1/BOTTLE2 findings."""
    from audit_code.adapters.python import audit_phd
    from audit_code.core.audit_shared import thread_capture_stdout

    audit_phd.ROOT = target.resolve()
    with thread_capture_stdout() as buf:
        try:
            audit_phd.main(["audit_phd", "--path", str(target), "--json"])
        except SystemExit:
            pass  # audit: ok (json mode always exits — output is captured)

    lines = buf.getvalue().splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() in ("{", "{}"))
        data = json.loads("\n".join(lines[start:]))
    except (StopIteration, json.JSONDecodeError):
        data = {}
    found = {cid: list(data.get(cid, [])) for cid in ("BOTTLE1", "BOTTLE2")}
    for cid, items in _bottleneck_languages(target).items():
        found[cid].extend(items)
    return found


def _bottleneck_languages(target: Path) -> dict:
    """BOTTLE1/BOTTLE2 from every other language with a ``bottleneck`` hook
    (OCaml: sequential Lwt_list.*_s, blocking calls inside Lwt/Eio)."""
    from audit_code.adapters._registry import LANGUAGES
    from audit_code.engines.polyglot import engine as polyglot

    hooked = [
        (lang.name, lang.bottleneck)
        for lang in LANGUAGES
        if lang.bottleneck is not None
    ]
    if not hooked:
        return {}
    detected = polyglot.detect(target)
    found: dict[str, list[dict]] = {"BOTTLE1": [], "BOTTLE2": []}
    for name, steps in hooked:
        files = detected.get(name)
        if files:
            for cid, items in steps.static(target, files).items():
                found[cid].extend(items)
    return found


def _bottleneck_hotspots(prof: dict) -> dict:
    """Reduce scalene profile JSON to the top CPU/memory lines."""
    spots = []
    for fname, fdata in (prof.get("files") or {}).items():
        for ln in fdata.get("lines", []):
            cpu = (
                float(ln.get("n_cpu_percent_python") or 0)
                + float(ln.get("n_cpu_percent_c") or 0)
                + float(ln.get("n_sys_percent") or 0)
            )
            mem = float(ln.get("n_peak_mb") or 0)
            if cpu < 1.0 and mem < 10.0:
                continue
            spots.append(
                {
                    "file": fname,
                    "line": int(ln.get("lineno") or 0),
                    "cpu_percent": round(cpu, 1),
                    "peak_mb": round(mem, 1),
                    "source": (ln.get("line") or "").rstrip()[:80],
                }
            )
    spots.sort(key=lambda s: (-s["cpu_percent"], -s["peak_mb"]))
    return {
        "elapsed_sec": round(float(prof.get("elapsed_time_sec") or 0), 2),
        "hotspots": spots[:15],
    }


_QUALITY_GATE_FUNCS = (
    "_q0_syntax",
    "_q1_black",
    "_q2_ruff",
    "_q3_mypy",
    "_q4_cves",
    "_q5_never_executed",
    "_q6_docstrings",
    "_q7_test_hygiene",
    "_q8_mutation",
    "_q9_scalene",
)


def _bottleneck_quality_timing(target: Path) -> dict:
    """Run the quality audit in-process, timing each Q-gate.

    `quality.run()` looks up `_q1_black` etc. by name in its own module
    globals at call time, so patching those names on the module (then
    restoring them) is enough to time each gate without touching run()."""
    import time

    from audit_code.adapters.python import quality

    elapsed: dict[str, float] = {}
    originals = {name: getattr(quality, name) for name in _QUALITY_GATE_FUNCS}

    def _make_timed(name, fn):
        def _timed(*args, **kwargs):
            t0 = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed[name] = elapsed.get(name, 0.0) + (time.perf_counter() - t0)

        return _timed

    for name, fn in originals.items():
        setattr(quality, name, _make_timed(name, fn))

    t0 = time.perf_counter()
    try:
        quality.run(target)
    finally:
        for name, fn in originals.items():
            setattr(quality, name, fn)
    total = time.perf_counter() - t0

    gates = [
        {"name": name, "sec": round(secs, 2)}
        for name, secs in sorted(elapsed.items(), key=lambda kv: -kv[1])
    ]
    return {"total_sec": round(total, 2), "gates": gates}


def _has_python(target: Path) -> bool:
    """Any auditable file of the Python adapter's extensions under *target*?"""
    from audit_code.adapters._registry import LANGUAGES
    from audit_code.core.audit_shared import should_audit

    exts = [
        ext
        for lang in LANGUAGES
        if lang.name == "python" and lang.adapter is not None
        for ext in lang.adapter.extensions
    ]
    return any(
        should_audit(p, relative_to=target)
        for ext in exts
        for p in target.rglob(f"*{ext}")
    )


def _bottleneck_test_timing(target: Path) -> tuple[dict | None, str, str] | None:
    """`bottle tests` for the first language whose suite the project has.

    Returns ``(data, note, title)``, or ``None`` when no language claims it.
    """
    from audit_code.adapters._registry import LANGUAGES

    for lang in LANGUAGES:
        if lang.bottleneck is None:
            continue
        got = lang.bottleneck.test_timing(target)
        if got is not None:
            return got[0], got[1], lang.bottleneck.timing_title
    return None


def _bottleneck_profile(target: Path, spec: str) -> tuple[dict | None, str]:
    """Run scalene against *spec* ('tests' or a script). Returns (data, note)."""
    import tempfile

    from audit_code.adapters.python.quality import _run, _tool

    tool = _tool("scalene", target)
    if not tool:
        return None, "SKIP: scalene not installed (pip install scalene)"

    if spec == "tests":
        prog = ["-m", "pytest", "tests/", "-x", "-q"]
    else:
        script = Path(spec) if Path(spec).is_absolute() else target / spec
        if not script.exists():
            return None, f"SKIP: profile target not found: {spec}"
        prog = [str(script)]

    with tempfile.TemporaryDirectory() as td:
        out_json = Path(td) / "scalene.json"
        flags = ["--cli", "--json", "--outfile", str(out_json)]
        # scalene >= 2.x moved to `scalene run <args>`; older versions take
        # the args directly. Try the new form first, fall back to legacy.
        rc, out = _run(tool.split() + ["run"] + flags + prog, target, timeout=600)
        if not out_json.exists() or not out_json.stat().st_size:
            rc, out = _run(tool.split() + flags + prog, target, timeout=600)
        if not out_json.exists() or not out_json.stat().st_size:
            tail = "\n    ".join(out.strip().splitlines()[-3:])
            return None, f"SKIP: scalene produced no output (exit {rc})\n    {tail}"
        try:
            prof = json.loads(out_json.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            return None, f"SKIP: cannot parse scalene output ({e})"
    return _bottleneck_hotspots(prof), ""


def _handle_bottleneck() -> None:  # audit: ok (CLI entry point)
    """`bottle [tests|script.py] [--path DIR] [--json FILE]` — find bottlenecks."""
    idx = next(i for i, a in enumerate(sys.argv) if a in ("bottle", "bottleneck", "B"))
    args = sys.argv[idx + 1 :]
    if args and args[0] in ("help", "-H", "--help"):
        print(
            "bottle — find performance bottlenecks (static + runtime)\n\n"
            "  bottle                 static scan: BOTTLE1 await-in-loop (MEDIUM),\n"
            "                         BOTTLE2 sync blocking I/O in async def (HIGH)\n"
            "                         (OCaml: Lwt_list.*_s / blocking calls in Lwt/Eio;\n"
            "                          Rust: .await in for / blocking calls in async)\n"
            "  bottleneck | B         same command, other spellings\n"
            "  bottle tests           + scalene runtime profile of the pytest suite\n"
            "                           (dune projects: slowest commands `dune test` ran;\n"
            "                            cargo projects: slowest test binaries)\n"
            "  bottle app.py          + scalene runtime profile of a script\n"
            "  bottle quality         + per-gate timing of `audit-test --quality`\n"
            "  bottle --path <dir>    audit another project\n"
            "  bottle --json <file>   write findings as JSON\n\n"
            "Scalene profiling needs scalene (pip install scalene); `bottle quality`\n"
            "needs nothing extra — it times each Q-gate in-process.\n"
            "Exit 1 when BOTTLE2 (HIGH) findings exist, else 0."
        )
        sys.exit(0)

    root, json_file, leftover = _split_path_json(args)
    target = find_target_root(root)
    warn_missing(target)
    static = _bottleneck_static(target)
    b1 = static.get("BOTTLE1", [])
    b2 = static.get("BOTTLE2", [])

    profile: dict | None = None
    prof_note = ""
    gate_timing: dict | None = None
    ml_timing: dict | None = None
    ml_note = ""
    ml_title = ""
    if leftover and leftover[0] == "quality":
        gate_timing = _bottleneck_quality_timing(target)
    elif leftover:
        timed = _bottleneck_test_timing(target) if leftover[0] == "tests" else None
        if timed is not None:
            ml_timing, ml_note, ml_title = timed
        # Python's scalene profile, unless another language's suite was timed
        # and the project has no Python
        if not (timed is not None and not _has_python(target)):
            profile, prof_note = _bottleneck_profile(target, leftover[0])

    out: list[str] = []
    for cid, sev, title, items in (
        ("BOTTLE2", "HIGH", "sync blocking I/O inside async def", b2),
        ("BOTTLE1", "MEDIUM", "await inside a loop (sequential async)", b1),
    ):
        out.append("=" * 74)
        out.append(f"{cid} [{sev}] {title} - {len(items)} finding(s)")
        out.append("=" * 74)
        for it in items[:25]:
            loc = f"{it['file']}:{it['line']}"
            out.append(f"  {loc:52} {it['msg']}")
        if len(items) > 25:
            out.append(f"  ... +{len(items) - 25} more")
        out.append("")

    if gate_timing is not None:
        out.append("=" * 74)
        out.append("RUNTIME [PROFILE] quality gate timing")
        out.append("=" * 74)
        out.append(f"  total: {gate_timing['total_sec']}s")
        for g in gate_timing["gates"]:
            out.append(f"  {g['name']:<24} {g['sec']:>8.2f}s")
        if not gate_timing["gates"]:
            out.append("  no gates ran (nothing to time)")
    if ml_timing is not None or ml_note:
        out.append("=" * 74)
        out.append(f"RUNTIME [PROFILE] {ml_title}")
        out.append("=" * 74)
        if ml_note:
            out.append(f"  {ml_note}")
        if ml_timing is not None:
            out.append(f"  elapsed: {ml_timing['elapsed_sec']}s")
            for p in ml_timing["processes"]:
                out.append(f"  {p['sec']:>8.2f}s  {p['command']}")
            if not ml_timing["processes"]:
                out.append("  the trace held no process events")
    if gate_timing is None and not (
        (ml_timing is not None or ml_note) and profile is None and not prof_note
    ):
        out.append("=" * 74)
        out.append("RUNTIME [PROFILE] scalene hotspots")
        out.append("=" * 74)
        if prof_note:
            out.append(f"  {prof_note}")
        elif profile is not None:
            out.append(
                f"  elapsed: {profile['elapsed_sec']}s — top lines by CPU/memory:"
            )
            for s in profile["hotspots"]:
                loc = f"{s['file']}:{s['line']}"
                out.append(
                    f"  {loc:44} cpu {s['cpu_percent']:5.1f}%  "
                    f"peak {s['peak_mb']:7.1f}MB  {s['source']}"
                )
            if not profile["hotspots"]:
                out.append("  no line above 1% CPU / 10MB peak")
        else:
            out.append(
                "  static scan only — profile with: bottle tests | bottle app.py | bottle quality"
            )
    out.append("")
    out.append(f"SUMMARY  HIGH: {len(b2)}   MEDIUM: {len(b1)}")

    data = {
        "static": {"BOTTLE1": b1, "BOTTLE2": b2},
        "profile": profile,
        "profile_note": prof_note,
        "quality_gate_timing": gate_timing,
        "test_timing": ml_timing,
        "test_timing_note": ml_note,
        # the names these had when only OCaml was timed
        "ocaml_test_timing": ml_timing,
        "ocaml_test_note": ml_note,
        "summary": {"high": len(b2), "medium": len(b1)},
    }
    _emit(data, json_file, "\n".join(out))
    sys.exit(EXIT_FAIL if b2 else EXIT_PASS)
