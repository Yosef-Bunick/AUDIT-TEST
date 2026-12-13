"""cpp rules for the portable polyglot engine (wiring / phd / runtime)."""

import re

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="cpp",
    extensions=(".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"),
    # C/C++ linkage + headers make dead-symbol detection unreliable; skip wiring
    # but still apply the portable pattern rules.
    supports_wiring=False,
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
            r"catch\s*\(\s*\.\.\.\s*\)",
        ),
        _rule(
            "poly-unsafe-c",
            Severity.HIGH,
            "unsafe C function (gets/strcpy/sprintf) — buffer overflow risk",
            r"\b(gets|strcpy|strcat|sprintf|system)\s*\(",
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
