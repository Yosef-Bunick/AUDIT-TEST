"""Rust's call-graph, panic-trace, profiling and ``bottle`` hooks.

Kept free of tree-sitter imports so the registry can load it without the
grammar; the grammar-dependent modules are imported inside each hook.
"""

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from audit_code.adapters._language import BottleneckSteps
from audit_code.adapters.base import run_tool, which
from audit_code.adapters.rust.cargo import cargo_test
from audit_code.engines.lang_profile import profile_files

# Newer toolchains add the thread id; before 1.73 the message came first.
_PANIC = re.compile(
    r"(?m)^thread '[^\n]*'(?: \(\d+\))? panicked at "
    r"(?:'[^\n]*', )?(?P<file>[^\n]+?):(?P<line>\d+):\d+"
)
# "   3: demo::inner" then "             at ./src/main.rs:2:5"
_FRAME = re.compile(
    r"(?m)^\s*\d+:\s+(?:0x[0-9a-f]+ - )?(?P<func>\S[^\n]*)\n"
    r"\s+at (?P<file>[^\n]+?):(?P<line>\d+)(?::\d+)?\s*$"
)
_FUNC_NOISE = re.compile(r"::h[0-9a-f]{16}$|::\{\{closure\}\}|::closure\$\d+|<[^<>]*>")
# Frames of the standard library and of dependencies.
_FOREIGN = ("/rustc/", "/.cargo/registry/", "/.cargo/git/", "/rustlib/src/")

_RUNNING = re.compile(r"^\s*(?:Running (?P<unit>.+?) \(|Doc-tests (?P<doc>\S+))")
_FINISHED = re.compile(r"^test result:.*finished in (?P<sec>[\d.]+)s")


def load_callgraph() -> Callable:
    """Import the Rust call-graph loader (needs tree_sitter_rust)."""
    from audit_code.adapters.rust.callgraph import load_rust

    return load_rust


def _function(symbol: str) -> str:
    """`<a::B as c::D>::run::h0123…` → `run`."""
    previous = None
    while previous != symbol:
        previous, symbol = symbol, _FUNC_NOISE.sub("", symbol.strip())
    return symbol.rsplit("::", 1)[-1]


def parse_backtrace(text: str) -> list[tuple[str, int, str]]:
    """Frames of a Rust panic, outermost first.

    A backtrace (``RUST_BACKTRACE=1``) lists the panic first, so its frames
    are reversed; without one the panic site is the only frame.
    """
    panics = list(_PANIC.finditer(text))
    if not panics:
        return []
    last = panics[-1]
    frames = [
        (m["file"], int(m["line"]), _function(m["func"]))
        for m in _FRAME.finditer(text, last.end())
        if not any(part in m["file"].replace("\\", "/") for part in _FOREIGN)
    ]
    site = (last["file"], int(last["line"]), "")
    return list(reversed(frames)) if frames else [site]


def profile(root: Path, files: list[Path], encoding: str, heavy_libs, read):
    """Profile each ``.rs`` file."""
    try:
        from audit_code.adapters.rust.profile import profile_file
    except ModuleNotFoundError:
        return profile_files(root, files, encoding, heavy_libs, read, None)
    return profile_files(root, files, encoding, heavy_libs, read, profile_file)


def _static(target: Path, files: list[Path]) -> dict[str, list[dict]]:
    """BOTTLE1 `.await` in a for loop, BOTTLE2 blocking calls in async code."""
    try:
        from audit_code.adapters.rust.phd import BOTTLENECK_RULES, run
    except ModuleNotFoundError:
        return {}  # grammar missing: the phd audit already reports the SKIP
    found: dict[str, list[dict]] = {"BOTTLE1": [], "BOTTLE2": []}
    for f in run(target, files):
        cid = BOTTLENECK_RULES.get(f.rule_id)
        if cid:
            found[cid].append({"file": f.file, "line": f.line, "msg": f.message})
    return found


def parse_test_times(output: str) -> list[dict]:
    """Slowest test binaries in `cargo test` output, compile time excluded."""
    timed: list[dict] = []
    current = "?"
    for line in output.splitlines():
        started = _RUNNING.match(line)
        if started:
            current = started["unit"] or f"doc-tests {started['doc']}"
            continue
        done = _FINISHED.match(line)
        if done:
            timed.append({"command": current, "dir": "", "sec": float(done["sec"])})
    return sorted(timed, key=lambda t: -t["sec"])


def _test_timing(target: Path) -> tuple[dict | None, str] | None:
    """`bottle tests` on a cargo project: rank its test binaries."""
    if not (target / "Cargo.toml").is_file():
        return None
    if not which("cargo"):
        return None, "cargo not installed — Rust test timing needs it"
    # Build first, so the time shown is the tests' own. `Running` lines go to
    # stderr and results to stdout; cargo runs the binaries one at a time, so
    # merging them keeps each result under its binary.
    cmd = [part for part in cargo_test() if part != "-q"]
    rc, _out, err = run_tool([*cmd, "--no-run"], target, 3600)
    if rc != 0:
        return None, f"`cargo test` does not build (exit {rc}): {err.strip()[-200:]}"
    start = time.perf_counter()
    rc, output = _merged(cmd, target)
    timing = {
        "elapsed_sec": round(time.perf_counter() - start, 2),
        "suite_exit": rc,
        "processes": parse_test_times(output),
    }
    return timing, "" if rc == 0 else f"note: `cargo test` exited {rc}"


def _merged(cmd: list[str], cwd: Path) -> tuple[int, str]:
    """Run *cmd* with stderr folded into stdout, in the order written."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3600,
        )
    except subprocess.TimeoutExpired:
        return -1, ""
    return proc.returncode, proc.stdout


BOTTLENECK = BottleneckSteps(
    static=_static,
    test_timing=_test_timing,
    timing_title="cargo test - slowest test binaries",
)
