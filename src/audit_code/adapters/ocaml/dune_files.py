"""Reading dune files: comments, top-level stanzas, and the dune files of a
project.

Shared by the opam-deps check and bisect_ppx coverage, so both see a dune
file the same way. Comments (``;`` to end of line) are stripped first.
"""

import os
import re
from pathlib import Path

SKIP_DIRS = {"_build", "_opam", ".git", "node_modules"}
_COMMENT = re.compile(r";[^\n]*")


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


def dune_files(root: Path):
    """Every ``dune`` file under *root*, skipping build/opam/VCS dirs."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if "dune" in filenames:
            yield Path(dirpath, "dune")
