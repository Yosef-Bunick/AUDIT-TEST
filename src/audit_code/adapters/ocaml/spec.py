"""ocaml rules for the portable polyglot engine (wiring / phd / runtime)."""

import re
from pathlib import Path

from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

# Points where the OCaml lexer state can change: string, char and quoted-string
# literals, and comment open/close.
_OCAML_SPECIAL = re.compile(r"[\"'{(*]")


_OCAML_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)


_OCAML_CHAR = re.compile(
    r"'(?:\\(?:[\\\"'ntbr ]|\d{3}|x[0-9A-Fa-f]{2}|o[0-3][0-7]{2})|[^\\'\n])'"
)


_OCAML_QUOTED_OPEN = re.compile(r"\{([a-z_]*)\|")


_NOT_NEWLINE = re.compile(r"[^\n]")


def _ocaml_literal_end(text: str, i: int) -> int | None:
    """End offset of the string/char/quoted-string literal starting at *i*,
    or None when no literal starts there (e.g. a type variable ``'a``)."""
    c = text[i]
    if c == '"':
        m = _OCAML_STRING.match(text, i)
        return m.end() if m else len(text)  # unterminated: string to EOF
    if c == "'":
        # A prime after an identifier (`x'`) is part of the name, not a char.
        if i and (text[i - 1].isalnum() or text[i - 1] in "_'"):
            return None
        m = _OCAML_CHAR.match(text, i)
        return m.end() if m else None
    if c == "{":
        m = _OCAML_QUOTED_OPEN.match(text, i)
        if m:
            close = "|" + m.group(1) + "}"
            k = text.find(close, m.end())
            return len(text) if k == -1 else k + len(close)
    return None


def mask_ocaml_comments(text: str) -> str:
    """Blank ``(* ... *)`` comments (nested, newline-preserving).

    String literals are left intact but honoured as the OCaml lexer does: a
    ``"(*"`` in a string opens nothing, and a ``"*)"`` inside a comment's
    string does not close it.
    """
    out: list[str] = []
    depth = 0
    start = 0  # start of the not-yet-emitted span
    i = 0
    n = len(text)
    while True:
        m = _OCAML_SPECIAL.search(text, i)
        if m is None:
            break
        i = m.start()
        end = _ocaml_literal_end(text, i)
        if end is not None:
            i = end
        elif text.startswith("(*", i):
            if depth == 0:
                out.append(text[start:i])
                start = i
            depth += 1
            i += 2
        elif depth and text.startswith("*)", i):
            depth -= 1
            i += 2
            if depth == 0:
                out.append(_NOT_NEWLINE.sub(" ", text[start:i]))
                start = i
        else:
            i += 1
        if i >= n:
            break
    tail = text[start:]
    out.append(_NOT_NEWLINE.sub(" ", tail) if depth else tail)
    return "".join(out)


# An interface that pulls values in without naming them (`include S`,
# `module type of M`) exports names the .mli text never lists.
_OCAML_OPAQUE_MLI = re.compile(r"\binclude\b|\bmodule\s+type\s+of\b")


# dune stanzas: executables and tests link their modules privately; a library
# exposes every module without an .mli to its dependants.
_DUNE_PRIVATE_STANZA = re.compile(r"\((?:executables?|tests?)\b")


_DUNE_LIBRARY_STANZA = re.compile(r"\(library\b")


_DUNE_COMMENT = re.compile(r";[^\n]*")


def _dune_dir_is_private(directory: Path, encoding: str) -> bool:
    """True when the directory's `dune` file builds only executables/tests,
    so no module in it is visible outside that program."""
    try:
        text = (directory / "dune").read_text(encoding=encoding, errors="replace")
    except OSError:
        return False
    text = _DUNE_COMMENT.sub("", text)
    return bool(_DUNE_PRIVATE_STANZA.search(text)) and not (
        _DUNE_LIBRARY_STANZA.search(text)
    )


def _ocaml_exports_all(path: Path, sources: dict[Path, str], root: Path) -> bool:
    """True when every top-level value of *path* may be public.

    With an .mli, only an opaque one (include / module type of) exports
    everything. Without one, a module of a dune executable/test is private to
    that program; anything else (a library, or no dune file) is all-public.
    """
    if path.suffix != ".ml":
        return False
    mli = sources.get(path.with_suffix(".mli"))
    if mli is not None:
        return _OCAML_OPAQUE_MLI.search(mli) is not None
    return not _dune_dir_is_private(path.parent, configured_encoding(root))


SPEC = LangSpec(
    language="ocaml",
    extensions=(".ml", ".mli"),
    # Top-level (column-0) value bindings. A name listed in the .mli is
    # referenced by its `val` line, so only interface-hidden values can come
    # out dead; library files with no .mli are all-public (exports_all), while
    # dune executable/test modules are private and fully checked.
    defs=(
        _defp(
            r"(?m)^let(?:\[@[^\]\n]*\])?\s+(?:rec\s+)?"
            r"(?!(?:open|module|exception|rec)\b)(?P<name>[a-z]\w*)\b(?!')"
        ),
    ),
    mask=mask_ocaml_comments,
    exports_all=_ocaml_exports_all,
    phd_rules=(
        _rule(
            "poly-ocaml-obj-magic",
            Severity.HIGH,
            "Obj.magic defeats the type system — a wrong cast is a segfault",
            r"\bObj\.magic\b",
        ),
        _rule(
            "poly-ocaml-unmarshal",
            Severity.HIGH,
            "Marshal / input_value deserialisation is not type-safe — untrusted "
            "bytes can crash or corrupt memory (OSEC-2026-01, OSEC-2026-18)",
            r"\bMarshal\.from_(?:string|bytes|channel)\b|\binput_value\b",
        ),
        _rule(
            "poly-shell-exec",
            Severity.HIGH,
            "command run through the shell — injection risk, prefer "
            "Unix.create_process / open_process_args with an argv array",
            r"\bSys\.command\b|\bUnix\.(?:system|open_process(?:_in|_out|_full)?)\b"
            # exec*/create_process with an explicit `sh -c` argv is the same thing
            r"|\[\|\s*\"(?:/bin/|/usr/bin/)?(?:ba|da|z)?sh\"\s*;\s*\"-c\"",
        ),
        _rule(
            "poly-ocaml-dynlink-unsafe",
            Severity.HIGH,
            "Dynlink.allow_unsafe_modules true — loaded code can break type safety",
            r"\bDynlink\.allow_unsafe_modules\s+true\b",
        ),
        _rule(
            "poly-ocaml-mutex-unprotected",
            Severity.MEDIUM,
            "manual Mutex.lock — an exception before unlock leaves it held "
            "(deadlock); use Mutex.protect",
            r"\bMutex\.lock\b",
        ),
        _rule(
            "poly-ocaml-nan-compare",
            Severity.MEDIUM,
            "comparison with nan is always false (or always true for <>) — "
            "use Float.is_nan",
            r"\b(?:if|when|assert)\b[^\n;]*?(?:[^<>:=!]=|<>|==|!=)\s*(?:Float\.)?nan\b"
            r"|\b(?:if|when|assert)\b[^\n;]*?\b(?:Float\.)?nan\s*(?:=|<>|==|!=)(?!=)",
        ),
        _rule(
            "poly-ocaml-unsafe-access",
            Severity.MEDIUM,
            "unsafe_* skips bounds checks or aliases mutable bytes as a string "
            "— misuse corrupts memory",
            # Bytes.unsafe_to_string is the documented ownership hand-off once
            # a buffer is finished (the stdlib's own idiom), not a hazard.
            r"\b(?:Array|Bytes|String)\.unsafe_(?!to_string\b)\w+",
        ),
        _rule(
            "poly-partial",
            Severity.MEDIUM,
            "partial function (List.hd / tl / nth, Option.get) raises on bad input",
            r"\bList\.(?:hd|tl|nth)\b|\bOption\.get\b",
            # Base/Core shadow these with option-returning versions.
            unless_file=r"\bopen!?\s+(?:Base|Core|Core_kernel)\b",
        ),
        _rule(
            "poly-broad-catch",
            Severity.MEDIUM,
            "catch-all `with _ ->` also swallows Out_of_memory / Stack_overflow "
            "— match the specific exceptions",
            r"\bwith\s*\|?\s*_\s*->",
        ),
        _rule(
            "poly-ocaml-stub",
            Severity.MEDIUM,
            "failwith placeholder — unimplemented code path raises at runtime",
            r"\bfailwith\s+\"(?:TODO|FIXME|not implemented|unimplemented)",
            re.I,
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "print_endline / Printf.printf left in source",
            r"\b(?:print|prerr)_endline\b|\bPrintf\.e?printf\b",
            # In a ppx_expect test, printing *is* the assertion.
            unless_file=r"let%expect_test\b|\[%expect\b",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.ocaml.phd import run

    return run
