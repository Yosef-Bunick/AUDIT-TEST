"""The per-file loop behind a language's ``profile`` hook."""

from collections.abc import Callable
from pathlib import Path

# (source, path relative to the root, heavy_libs) -> the file's tallies
ProfileFile = Callable[[bytes, str, frozenset[str]], dict]


def profile_files(
    root: Path,
    files: list[Path],
    encoding: str,
    heavy_libs,
    read: Callable[[Path, str], str | None],
    profile_file: ProfileFile | None,
) -> list[tuple[str, dict] | None]:
    """One ``(text, tallies)`` per file, ``None`` for a file that could not be
    read — or for every file when *profile_file* is None (grammar missing)."""
    out: list[tuple[str, dict] | None] = []
    for path in files:
        text = read(path, encoding) if profile_file is not None else None
        if text is None or profile_file is None:
            out.append(None)
            continue
        try:
            rel = str(path.relative_to(root))
        except ValueError:
            rel = path.name
        out.append((text, profile_file(text.encode("utf-8"), rel, heavy_libs)))
    return out
