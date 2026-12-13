"""Reading dune files: top-level stanzas and the test executables they build.

Shared by the opam-deps check and the Mutaml runner, so both see a dune file
the same way. Comments (``;`` to end of line) are stripped first.
"""

import os
import re
from pathlib import Path

SKIP_DIRS = {"_build", "_opam", ".git", "node_modules", "_mutations"}
_COMMENT = re.compile(r";[^\n]*")
_TEST_NAMES = re.compile(r"\((?:name|names)\s+([^()]+)\)")


def strip_comments(text: str) -> str:
    return _COMMENT.sub("", text)


def stanzas(text: str) -> list[str]:
    """Top-level s-expressions of a dune file."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                out.append(text[start : i + 1])
    return out


def stanza_kind(stanza: str) -> str:
    parts = stanza[1:].split(None, 1)
    return parts[0] if parts else ""


def dune_files(root: Path):
    """Every ``dune`` file under *root*, skipping build/opam/VCS dirs."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if "dune" in filenames:
            yield Path(dirpath, "dune")


def test_executables(root: Path, encoding: str = "utf-8") -> list[str]:
    """``_build/default/<dir>/<name>.exe`` for every (test)/(tests) stanza."""
    exes = []
    for path in dune_files(root):
        text = strip_comments(path.read_text(encoding=encoding, errors="replace"))
        rel_dir = path.parent.relative_to(root).as_posix()
        for st in stanzas(text):
            if stanza_kind(st) not in ("test", "tests"):
                continue
            m = _TEST_NAMES.search(st)
            for name in m.group(1).split() if m else ():
                prefix = "" if rel_dir == "." else rel_dir + "/"
                exes.append(f"_build/default/{prefix}{name}.exe")
    return exes
