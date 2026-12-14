"""prune_trace.py — the recorder half of `audit-test prune`.

Runs inside the TARGET's process (launched by prune.py as a script path, so
the target's interpreter never needs audit_code installed) and records one
real run of a command:

  lines   every project line that executed (each line reported once)
  edges   caller line -> callee def, for every project-to-project call
  io      every file opened for read or write, with the project call stack
          at that moment (innermost project frame first)

Usage (internal):
  python prune_trace.py OUT.json ROOT WRITERS_JSON -- script.py args...
  python prune_trace.py OUT.json ROOT WRITERS_JSON -- -m package args...

Standard library only. Python 3.12+ uses sys.monitoring (cheap: each line
and each non-writer call site disables itself after its first hit); older
interpreters fall back to sys.settrace.
"""

from __future__ import annotations

import json
import os
import runpy
import sys

_SKIP_SUFFIXES = (".py", ".pyc", ".pyd", ".so", ".dll", ".pth", ".pyi")


class Recorder:
    """Collects lines, call edges and file I/O for code under ``root``."""

    def __init__(self, root: str, writers: list[str]):
        self.root = os.path.normcase(os.path.abspath(root)) + os.sep
        self.writers = list(writers)
        self._writer_objs: dict[str, object] = {}
        self.lines: dict[str, set[int]] = {}
        self.edges: set[tuple[str, int, str, int, str]] = set()
        self.io: list[dict] = []
        self._seen_io: set[tuple[str, str, tuple]] = set()
        self._mine: dict[str, bool] = {}
        self.active = True

    # ── helpers ─────────────────────────────────────────────────────────

    def mine(self, filename: str) -> bool:
        """True when ``filename`` belongs to the traced project."""
        hit = self._mine.get(filename)
        if hit is None and filename.startswith("<"):
            hit = False  # <frozen importlib...>, <string>: not files, never ours
            self._mine[filename] = hit
        if hit is None:
            norm = os.path.normcase(os.path.abspath(filename))
            hit = norm.startswith(self.root) and "site-packages" not in norm
            self._mine[filename] = hit
        return hit

    def stack(self, frame) -> list[list]:
        """Project frames from ``frame`` outwards, innermost first."""
        out = []
        while frame is not None:
            if self.mine(frame.f_code.co_filename):
                out.append([frame.f_code.co_filename, frame.f_lineno])
            frame = frame.f_back
        return out

    def note_io(self, op: str, path, frame) -> None:
        """Record one file open (deduplicated by path + op + stack)."""
        if not self.active or isinstance(path, int) or path is None:
            return
        try:
            path = os.fsdecode(path)
        except TypeError:
            return
        if op == "read" and path.lower().endswith(_SKIP_SUFFIXES):
            return
        st = self.stack(frame)
        if not st:
            return  # opened by library/interpreter code alone (imports, caches)
        key = (op, path, tuple(map(tuple, st)))
        if key in self._seen_io:
            return
        self._seen_io.add(key)
        self.io.append(
            {"op": op, "path": os.path.abspath(path), "stack": st, "seq": len(self.io)}
        )

    # ── event sinks ─────────────────────────────────────────────────────

    def on_line(self, filename: str, line: int) -> None:
        """A project line executed."""
        self.lines.setdefault(filename, set()).add(line)

    def on_start(self, code, frame) -> None:
        """A project function started: record the nearest project caller."""
        back = frame.f_back
        while back is not None and not self.mine(back.f_code.co_filename):
            back = back.f_back
        if back is not None:
            self.edges.add(
                (
                    back.f_code.co_filename,
                    back.f_lineno,
                    code.co_filename,
                    code.co_firstlineno,
                    code.co_name,
                )
            )

    def audit_hook(self, event: str, args) -> None:
        """sys.addaudithook target: catches every Python-level open()."""
        if event != "open" or not self.active:
            return
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        if isinstance(mode, str):
            writing = any(c in mode for c in "wax+")
        else:
            wbits = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT
            writing = bool((flags or 0) & wbits)
        self.note_io("write" if writing else "read", path, sys._getframe(1))

    def is_writer(self, fn) -> bool:
        """Is ``fn`` one of the configured writers? Matched by identity: C
        functions such as cv2.imwrite carry no module name to match on."""
        for w in self.writers:
            obj = self._writer_objs.get(w)
            if obj is None:
                obj = self._resolve(w)
                if obj is None:
                    continue  # its module is not imported (yet)
                self._writer_objs[w] = obj
            if fn is obj:
                return True
        return False

    @staticmethod
    def _resolve(dotted: str):
        parts = dotted.split(".")
        for i in range(len(parts) - 1, 0, -1):
            mod = sys.modules.get(".".join(parts[:i]))
            if mod is None:
                continue
            obj = mod
            for attr in parts[i:]:
                obj = getattr(obj, attr, None)
            return obj
        return None

    def dump(self, out: str) -> None:
        """Write the recording as JSON."""
        data = {
            "lines": {f: sorted(v) for f, v in self.lines.items()},
            "edges": sorted(self.edges),
            # a write whose file is gone by the end was a temp file
            "io": [
                e for e in self.io if e["op"] == "read" or os.path.exists(e["path"])
            ],
        }
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(data, fh)


# ── wiring the recorder into the interpreter ────────────────────────────────


def _install_monitoring(rec: Recorder) -> None:
    mon = sys.monitoring
    tool = next(
        (t for t in (3, 4, 2) if mon.get_tool(t) is None), None
    )  # 0/1/5 are debugger/coverage/optimizer
    if tool is None:
        raise RuntimeError("prune: no free sys.monitoring tool id")
    mon.use_tool_id(tool, "audit-prune")
    disable = mon.DISABLE

    def on_line(code, line):
        if rec.mine(code.co_filename):
            rec.on_line(code.co_filename, line)
        return disable

    def on_start(code, _offset):
        if not rec.mine(code.co_filename):
            return disable
        rec.on_start(code, sys._getframe(1))
        return None

    def on_call(code, _offset, fn, arg0):
        if not rec.mine(code.co_filename):
            return disable
        if not rec.is_writer(fn):
            return disable
        rec.note_io("write", arg0, sys._getframe(1))
        return None

    mon.register_callback(tool, mon.events.LINE, on_line)
    mon.register_callback(tool, mon.events.PY_START, on_start)
    events = mon.events.LINE | mon.events.PY_START
    if rec.writers:
        mon.register_callback(tool, mon.events.CALL, on_call)
        events |= mon.events.CALL
    mon.set_events(tool, events)


def _install_settrace(rec: Recorder) -> None:
    """Fallback for Python < 3.12 (slower; no C-writer capture)."""

    def local(frame, event, _arg):
        if event == "line":
            rec.on_line(frame.f_code.co_filename, frame.f_lineno)
        return local

    def global_trace(frame, event, _arg):
        if event != "call" or not rec.mine(frame.f_code.co_filename):
            return None
        rec.on_start(frame.f_code, frame)
        rec.on_line(frame.f_code.co_filename, frame.f_lineno)
        return local

    sys.settrace(global_trace)


def _run_target(cmd: list[str]) -> None:
    if cmd[:1] == ["-m"]:
        sys.argv = [cmd[1], *cmd[2:]]
        runpy.run_module(cmd[1], run_name="__main__", alter_sys=True)
        return
    script = os.path.abspath(cmd[0])
    sys.argv = [script, *cmd[1:]]
    sys.path[0] = os.path.dirname(script)
    runpy.run_path(script, run_name="__main__")


def main(argv: list[str]) -> int:
    """Record one run of the command after ``--``."""
    if "--" not in argv or len(argv) < 5:
        print(__doc__, file=sys.stderr)
        return 2
    sep = argv.index("--")
    out, root, writers_json = argv[:3]
    cmd = argv[sep + 1 :]
    rec = Recorder(root, json.loads(writers_json))
    sys.addaudithook(rec.audit_hook)
    if hasattr(sys, "monitoring"):
        _install_monitoring(rec)
    else:
        _install_settrace(rec)
    code = 0
    try:
        _run_target(cmd)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        rec.active = False
        if not hasattr(sys, "monitoring"):
            sys.settrace(None)
        rec.dump(out)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
