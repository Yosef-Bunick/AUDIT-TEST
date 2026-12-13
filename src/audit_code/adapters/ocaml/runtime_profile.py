"""Runtime profile of an OCaml test suite — what `bottle tests` shows for dune.

dune records every command it spawns in its trace file. dune < 3.22 writes
Chrome-trace JSON there directly; 3.22+ writes csexp, converted with
``dune trace cat --chrome-trace --trace-file FILE``. Process events carry the
command line in ``args.process_args`` and their duration in ``dur`` (µs).
(The static size/structure profile is ``profile.py``.)
"""

import json
import shutil
import time
from pathlib import Path


def parse_chrome_trace(text: str, top: int = 15) -> list[dict]:
    """Slowest spawned processes in a Chrome-trace document (array, object with
    ``traceEvents``, or one JSON event per line)."""
    try:
        doc = json.loads(text)
        events = doc.get("traceEvents", []) if isinstance(doc, dict) else doc
    except ValueError:
        events = []
        for line in text.splitlines():
            line = line.strip().rstrip(",")
            if line.startswith("{"):
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    procs: list[dict] = []
    for ev in events:
        if not isinstance(ev, dict) or "dur" not in ev:
            continue
        if ev.get("cat") not in (None, "process"):
            continue
        args = ev.get("args") or {}
        argv = args.get("process_args") or []
        prog = str(args.get("prog") or ev.get("name") or "?")
        command = " ".join([Path(prog).name, *map(str, argv)]).strip()
        procs.append(
            {
                "command": command[:120],
                "dir": str(args.get("dir", "")),
                "sec": round(float(ev["dur"]) / 1e6, 3),
            }
        )
    procs.sort(key=lambda p: float(p["sec"]), reverse=True)
    return procs[:top]


def dune_test_timing(root: Path, run) -> tuple[dict | None, str]:
    """Run ``dune test --force`` with a trace file and rank what it spawned.

    *run(cmd, cwd, timeout)* → ``(rc, output)``. Returns ``(timing, note)``.
    """
    dune = shutil.which("dune")
    if not dune:
        return None, "dune not installed — OCaml test timing needs it"
    if not (root / "dune-project").exists():
        return None, "no dune-project — `dune test` cannot run"
    trace = root / "_build" / "audit-trace"
    trace.parent.mkdir(parents=True, exist_ok=True)
    trace.unlink(missing_ok=True)
    start = time.perf_counter()
    rc, _out = run(
        [dune, "test", "--root", ".", "--force", "--trace-file", str(trace)], root, 3600
    )
    elapsed = round(time.perf_counter() - start, 2)
    if not trace.exists():
        return None, f"dune wrote no trace file (exit {rc})"
    text = trace.read_text(encoding="utf-8", errors="replace")
    if not text.lstrip().startswith(("[", "{")):  # dune >= 3.22: csexp
        crc, text = run(
            [dune, "trace", "cat", "--chrome-trace", "--trace-file", str(trace)],
            root,
            300,
        )
        if crc != 0:
            return None, f"`dune trace cat` failed (exit {crc})"
    timing = {
        "elapsed_sec": elapsed,
        "suite_exit": rc,
        "processes": parse_chrome_trace(text),
    }
    return timing, "" if rc == 0 else f"note: `dune test` exited {rc}"
