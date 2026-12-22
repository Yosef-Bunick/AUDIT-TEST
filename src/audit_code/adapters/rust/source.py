"""Reading Rust source without a parser: comments, literals and test code.

Shared by the regex rules, the import graph and the gate, so they agree on
what is code and what is a test.
"""

import re
from pathlib import PurePosixPath

from audit_code.engines.polyglot.masking import blank, brace_end, mask, token_pattern

# Raw strings, strings, then chars. A lifetime ('a) has no closing quote, so
# it never matches the char form.
_TOKENS = token_pattern(
    r'\b(?:br|cr|r)(?P<hashes>#*)".*?"(?P=hashes)'
    r'|"(?:\\.|[^"\\])*"'
    r"|'(?:\\(?:x[0-9A-Fa-f]{2}|u\{[^}]*\}|.)|[^\\'\n])'"
)
# #[test], #[tokio::test], #[rstest], #[cfg(test)], #[cfg(all(test, ...))]
_TEST_ATTR = re.compile(
    r"#(?P<inner>!)?\[\s*(?:(?:\w+::)*(?:test|rstest|bench|test_case|proptest)\b[^\]]*"
    r"|cfg\s*\(\s*(?:test|(?:all|any)\s*\((?:[^\]]*,)?\s*test\b[^\]]*)\s*\)\s*)\]"
)
_ATTR = re.compile(r"\s*#\[")
_TEST_DIRS = frozenset({"tests", "benches"})
_TEST_STEMS = frozenset({"test", "tests"})


def mask_comments(text: str) -> str:
    """Blank comments; block comments nest in Rust."""
    return mask(text, _TOKENS, nested=True)


def mask_code(text: str) -> str:
    """Blank comments and the contents of literals."""
    return mask(text, _TOKENS, nested=True, literals=True)


def is_test_file(rel: str) -> bool:
    """Integration tests, benches, and `mod tests;` files."""
    path = PurePosixPath(rel.replace("\\", "/"))
    return (
        any(part in _TEST_DIRS for part in path.parts[:-1])
        or path.stem in _TEST_STEMS
        or path.stem.endswith(("_test", "_tests"))
    )


def find_test_spans(code: str) -> list[tuple[int, int]]:
    """Offsets of every test item in *code* (which must be mask_code output)."""
    spans: list[tuple[int, int]] = []
    done = 0
    for m in _TEST_ATTR.finditer(code):
        if m.start() < done:
            continue  # a #[test] inside a #[cfg(test)] module
        if m.group("inner"):
            return [(0, len(code))]  # #![cfg(test)]: the whole file
        item = m.end()
        while (attr := _ATTR.match(code, item)) is not None:
            close = code.find("]", attr.end())
            item = len(code) if close == -1 else close + 1
        done = brace_end(code, item)
        spans.append((m.start(), done))
    return spans


def lines_in_tests(text: str) -> set[int]:
    """1-based line numbers that belong to test items."""
    lines: set[int] = set()
    for start, end in find_test_spans(mask_code(text)):
        first = text.count("\n", 0, start) + 1
        lines.update(range(first, first + text.count("\n", start, end) + 1))
    return lines


def mask_rules(rel: str, text: str) -> str:
    """What the phd/runtime rules see: code only, with test code blanked.

    A test is supposed to panic, so `.unwrap()` there is not a finding.
    """
    if is_test_file(rel):
        return blank(text)
    code = mask_code(text)
    for start, end in find_test_spans(code):
        code = code[:start] + blank(code[start:end]) + code[end:]
    return code
