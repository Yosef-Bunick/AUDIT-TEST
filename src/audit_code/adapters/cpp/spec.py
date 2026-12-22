"""cpp rules for the portable polyglot engine (wiring / phd / runtime)."""

import re
from pathlib import Path

from audit_code.adapters.cpp.source import EXTENSIONS, mask_comments, mask_rules
from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule


def _local_defs(path: Path, text: str) -> list[tuple[str, int]]:
    from audit_code.adapters.cpp.phd import local_defs

    return local_defs(path, text)


SPEC = LangSpec(
    language="cpp",
    extensions=EXTENSIONS,
    # Headers and external linkage hide most callers, so wiring only judges
    # functions with internal linkage (static / anonymous namespace).
    local_defs=_local_defs,
    mask=mask_comments,
    mask_rules=mask_rules,
    phd_rules=(
        _rule(
            "poly-empty-catch",
            Severity.HIGH,
            "empty catch block silently swallows the error",
            r"catch\s*\([^)]*\)\s*\{\s*\}",
        ),
        _rule(
            "poly-catch-all",
            Severity.MEDIUM,
            "catch(...) swallows every exception type",
            # Rethrowing, storing, or aborting is not swallowing.
            r"catch\s*\(\s*\.\.\.\s*\)"
            r"(?!\s*\{[^{}]*\b(?:throw|current_exception|abort|terminate)\b)",
        ),
        _rule(
            "poly-unsafe-c",
            Severity.HIGH,
            "unsafe C function (gets/strcpy/sprintf) — buffer overflow risk",
            r"(?<![.>\w])(gets|strcpy|strcat|sprintf|system)\s*\(",
        ),
        _rule(
            "poly-cpp-raw-new",
            Severity.MEDIUM,
            "raw `new` — prefer std::make_unique/make_shared (RAII)",
            r"^(?!.*(?:unique_ptr|shared_ptr|make_unique|make_shared|//))"
            r"[^\n]*=\s*new\s+[A-Za-z_]",
            re.M,
        ),
        _rule(
            "poly-c-malloc-unchecked",
            Severity.MEDIUM,
            "malloc/calloc result used without a NULL check",
            r"=\s*(?:malloc|calloc|realloc)\s*\([^;\n]*\)\s*;"
            r"(?!\s*(?:if\b|assert\b|//|/\*))",
        ),
        _rule(
            "poly-c-alloc-overflow",
            Severity.INFO,
            "multiplication inside malloc() can overflow — "
            "use calloc() or check bounds",
            r"\bmalloc\s*\([^;{}\n]*\*[^;{}\n]*\)",
        ),
    ),
    runtime_rules=(UNBOUNDED,),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.cpp.phd import run

    return run
