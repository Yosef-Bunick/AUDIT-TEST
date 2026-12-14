"""OCaml's call-graph, backtrace and profiling hooks.

Kept free of tree-sitter imports so the registry can load it without the
grammar; the grammar-dependent modules are imported inside each hook.
"""

import re
from collections.abc import Callable
from pathlib import Path

# "Raised at M.f in file "m.ml", line 3, ..." / "Called from ...".
_OCAML_FRAME_RE = re.compile(
    r"^(?:Raised at|Re-raised at|Called from|Raised by primitive operation at)"
    r"\s+(?:(?P<func>\S+) in )?file \"(?P<file>[^\"]+)\""
    r"(?: \(inlined\))?, line (?P<line>\d+)",
    re.MULTILINE,
)


def load_callgraph() -> Callable:
    """Import the OCaml call-graph loader (needs tree_sitter_ocaml)."""
    from audit_code.adapters.ocaml.callgraph import load_ocaml

    return load_ocaml


def parse_backtrace(text: str) -> list[tuple[str, int, str]]:
    """Frames of an OCaml backtrace, outermost first.

    OCaml lists the raise first, so the frames are reversed.
    """
    frames = [
        (m.group("file"), int(m.group("line")), (m.group("func") or "").split(".")[-1])
        for m in _OCAML_FRAME_RE.finditer(text)
    ]
    return list(reversed(frames))


def profile(
    root: Path,
    files: list[Path],
    encoding: str,
    heavy_libs,
    read: Callable[[Path, str], str | None],
) -> list[tuple[str, dict] | None]:
    """Profile each ``.ml`` (with its ``.mli`` when present).

    One entry per ``.ml``; ``None`` marks a file that could not be read, or
    every file when the grammar is missing (counted, never guessed).
    """
    ml = [p for p in files if p.suffix == ".ml"]
    try:
        from audit_code.adapters.ocaml.profile import profile_file
    except ModuleNotFoundError:
        return [None] * len(ml)
    out: list[tuple[str, dict] | None] = []
    for path in ml:
        text = read(path, encoding)
        if text is None:
            out.append(None)
            continue
        mli_path = path.with_suffix(".mli")
        mli = read(mli_path, encoding) if mli_path.exists() else None
        try:
            rel_path = str(path.relative_to(root))
        except ValueError:
            rel_path = path.name
        out.append(
            (text, profile_file(text.encode("utf-8"), rel_path, mli, heavy_libs))
        )
    return out
