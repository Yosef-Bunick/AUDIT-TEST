"""Reading C/C++ source without a parser: comments, literals, file kinds."""

from pathlib import PurePosixPath

from audit_code.engines.polyglot.masking import mask, token_pattern

UNIT_EXTENSIONS = (".c", ".cc", ".cpp", ".cxx")
HEADER_EXTENSIONS = (".h", ".hpp", ".hh", ".hxx")
EXTENSIONS = UNIT_EXTENSIONS + HEADER_EXTENSIONS

# Raw strings, strings, then chars. The look-behind keeps a digit separator
# (1'000'000) from opening a char literal.
_TOKENS = token_pattern(
    r'\b(?:u8|u|U|L)?R"(?P<delim>[^()\\\s]*)\(.*?\)(?P=delim)"'
    r'|"(?:\\.|[^"\\\n])*"'
    r"|(?<![0-9A-Za-z_])(?:u8|u|U|L)?'(?:\\.|[^'\\\n])+'"
)
_TEST_DIRS = frozenset({"test", "tests", "unittest", "unittests"})


def mask_comments(text: str) -> str:
    return mask(text, _TOKENS)


def mask_code(text: str) -> str:
    """Blank comments and the contents of literals."""
    return mask(text, _TOKENS, literals=True)


def mask_rules(_rel: str, text: str) -> str:
    """What the phd/runtime rules see: code only."""
    return mask_code(text)


def is_test_file(rel: str) -> bool:
    path = PurePosixPath(rel.replace("\\", "/"))
    stem = path.stem.lower()
    return (
        any(part.lower() in _TEST_DIRS for part in path.parts[:-1])
        or stem.startswith("test_")
        or stem.endswith(("_test", "_tests", "_unittest"))
    )
