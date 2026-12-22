"""Argument helpers shared by the subcommands: path/--json parsing, output."""

import json
import sys
from pathlib import Path


def _split_path_json(args: list[str]) -> tuple[str | None, str, list[str]]:
    """Pull --path/-p, --json FILE, and path-like args out of *args*.

    Returns (root, json_file, leftover) so each handler can add its own flags.
    """
    root: str | None = None
    json_file = ""
    leftover: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--path", "-p"):
            root = args[i + 1] if i + 1 < len(args) else None
            i += 2
            continue
        if a == "--json":
            json_file = args[i + 1] if i + 1 < len(args) else ""
            i += 2
            continue
        if a.startswith(("/", "C:", "D:")):
            # a path-like arg that is an existing FILE is a handler operand
            # (e.g. `bottle C:\x\driver.py`), not the target directory
            if Path(a).is_file():
                leftover.append(a)
            else:
                root = a
            i += 1
            continue
        leftover.append(a)
        i += 1
    return root, json_file, leftover


def _emit(data: dict, json_file: str, summary: str) -> None:
    """Write JSON to *json_file* if given, else print the human *summary*."""
    if json_file:
        Path(json_file).write_text(
            json.dumps(data, indent=2, default=str), encoding="utf-8"
        )
        print(f"wrote {json_file}")
    else:
        print(summary)


def _pop_path_arg(args: list[str]) -> tuple[list[str], str | None]:
    """Remove `--path DIR` / `-p DIR` from *args*; return (rest, DIR or None)."""
    rest: list[str] = []
    root: str | None = None
    i = 0
    while i < len(args):
        if args[i] in ("--path", "-p") and i + 1 < len(args):
            root = args[i + 1]
            i += 2
            continue
        rest.append(args[i])
        i += 1
    return rest, root


# Options followed by a value (tests/test_cli.py checks this against the parser).
VALUE_FLAGS = frozenset(
    {
        "--path",
        "-p",
        "--skip",
        "-s",
        "--json",
        "--sarif",
        "--junit",
        "--profile",
        "--config",
    }
)


def command_words() -> list[tuple[int, str]]:
    """``(index, word)`` of each word in sys.argv that is neither an option nor
    an option's value: in ``--path gate``, ``gate`` is a folder."""
    words = []
    for i, arg in enumerate(sys.argv[1:], start=1):
        if not arg.startswith("-") and sys.argv[i - 1] not in VALUE_FLAGS:
            words.append((i, arg))
    return words


def command_index(*names: str) -> int:
    """Where the command (one of *names*) stands in sys.argv."""
    return next(i for i, word in command_words() if word in names)
