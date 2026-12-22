"""C and C++'s call-graph, crash-trace and profiling hooks.

Kept free of tree-sitter imports so the registry can load it without the
grammar; the grammar-dependent modules are imported inside each hook.
"""

import re
from collections.abc import Callable
from pathlib import Path

from audit_code.engines.lang_profile import profile_files

# AddressSanitizer and friends: "    #1 0x4f2a in ns::f(int) /src/a.cpp:12:5"
_SANITIZER = re.compile(
    r"^\s*#(?P<n>\d+)\s+0x[0-9a-fA-F]+\s+in\s+(?P<func>.+?)\s+"
    r"(?P<file>(?:[A-Za-z]:)?[^\s:]+\.\w+):(?P<line>\d+)(?::\d+)?\s*$"
)
# gdb: "#1  0x00401136 in ns::f (x=3) at src/a.cpp:12"
_GDB = re.compile(
    r"^\s*#(?P<n>\d+)\s+(?:0x[0-9a-fA-F]+\s+in\s+)?(?P<func>\S.*?)\s+at\s+"
    r"(?P<file>.+?\.\w+):(?P<line>\d+)\s*$"
)
_ANY_FRAME = re.compile(r"^\s*#(?P<n>\d+)\s")
# Valgrind: "==12==    by 0x401136: ns::f(int) (a.cpp:12)"
_VALGRIND = re.compile(
    r"^==\d+==\s+(?P<how>at|by) 0x[0-9A-Fa-f]+: (?P<func>.+) "
    r"\((?P<file>[^()]+?):(?P<line>\d+)\)\s*$"
)
_NESTED = re.compile(r"\([^()]*\)|<[^<>]*>|\{[^{}]*\}")

Frames = list[tuple[str, int, str]]


def load_callgraph() -> Callable:
    """Import the C/C++ call-graph loader (needs tree_sitter_cpp)."""
    from audit_code.adapters.cpp.callgraph import load_cpp

    return load_cpp


def _function(symbol: str) -> str:
    """`ns::Box<int>::get(int) const` → `get`."""
    previous = None
    while previous != symbol:
        previous, symbol = symbol, _NESTED.sub("", symbol)
    words = symbol.replace(" const", "").split()
    return words[-1].rsplit("::", 1)[-1] if words else ""


def _frame(m: re.Match) -> tuple[str, int, str]:
    return m["file"], int(m["line"]), _function(m["func"])


def parse_backtrace(text: str) -> Frames:
    """Frames of a sanitizer, gdb or Valgrind stack, outermost first.

    All three list the crash first. A report can hold several stacks (where
    memory was freed, where it was allocated); the first one is the crash.
    """
    stacks: list[Frames] = []
    for line in text.splitlines():
        m = _GDB.match(line) or _SANITIZER.match(line)
        numbered = _ANY_FRAME.match(line)
        grind = _VALGRIND.match(line)
        if (numbered and numbered["n"] == "0") or (grind and grind["how"] == "at"):
            stacks.append([])
        found = m or grind
        if found and stacks:
            stacks[-1].append(_frame(found))
    # gdb prints the current frame once more on its own before a full `bt`
    best = next((s for s in stacks if len(s) > 1), None)
    best = best or next((s for s in stacks if s), [])
    return list(reversed(best))


def profile(root: Path, files: list[Path], encoding: str, heavy_libs, read):
    """Profile each C/C++ file."""
    try:
        from audit_code.adapters.cpp.profile import profile_file
    except ModuleNotFoundError:
        return profile_files(root, files, encoding, heavy_libs, read, None)
    return profile_files(root, files, encoding, heavy_libs, read, profile_file)
