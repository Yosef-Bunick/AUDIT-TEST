"""Blank comments and literals so the regex rules only see code.

Languages with C-style comments share one scanner; each passes the regex for
its own literals. Every masked character becomes a space and newlines stay, so
offsets and line numbers still match the original text.
"""

import re

_NOT_NEWLINE = re.compile(r"[^\n]")
_BLOCK_EDGE = re.compile(r"/\*|\*/")


def blank(text: str) -> str:
    """*text* with everything but newlines replaced by spaces."""
    return _NOT_NEWLINE.sub(" ", text)


def token_pattern(literal: str) -> re.Pattern:
    """A scanner for *literal* plus ``//`` and ``/*`` comments."""
    return re.compile(
        rf"(?P<line>//(?:\\\r?\n|[^\n])*)|(?P<block>/\*)|(?P<lit>{literal})", re.S
    )


def _block_end(text: str, start: int, nested: bool) -> int:
    """End offset of the block comment opening at *start* (EOF if unclosed)."""
    if not nested:
        end = text.find("*/", start + 2)
        return len(text) if end == -1 else end + 2
    depth = 0
    for m in _BLOCK_EDGE.finditer(text, start):
        depth += 1 if m.group() == "/*" else -1
        if depth == 0:
            return m.end()
    return len(text)


def _blank_literal(lit: str) -> str:
    """Blank a literal's contents, keeping its prefix and quotes."""
    opening = min(i for i in (lit.find('"'), lit.find("'")) if i != -1)
    closing = lit.rfind(lit[opening])
    return lit[: opening + 1] + blank(lit[opening + 1 : closing]) + lit[closing:]


def mask(
    text: str, tokens: re.Pattern, *, nested: bool = False, literals: bool = False
) -> str:
    """Blank comments, and with *literals* the contents of literals too.

    Literals are always recognised, so ``"/*"`` in a string opens nothing.
    *nested* is for languages whose block comments nest.
    """
    out: list[str] = []
    done = 0
    while (m := tokens.search(text, done)) is not None:
        out.append(text[done : m.start()])
        if m.lastgroup == "lit":
            done = m.end()
            out.append(_blank_literal(m.group()) if literals else m.group())
            continue
        done = _block_end(text, m.start(), nested) if m.group() == "/*" else m.end()
        out.append(blank(text[m.start() : done]))
    out.append(text[done:])
    return "".join(out)


def brace_end(code: str, start: int) -> int:
    """Offset just past the item starting at *start*: its closing brace, or
    the ``;`` that ends it first. *code* must have its literals masked."""
    depth = 0
    for i in range(start, len(code)):
        ch = code[i]
        if ch in "{([":
            depth += 1
        elif ch in "})]":
            depth -= 1
            if depth <= 0 and ch == "}":
                return i + 1
        elif ch == ";" and depth == 0:
            return i + 1
    return len(code)
