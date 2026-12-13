"""swift rules for the portable polyglot engine (wiring / phd / runtime)."""

import re

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="swift",
    extensions=(".swift",),
    defs=(_defp(r"private\s+func\s+(?P<name>[A-Za-z_]\w*)\s*\("),),
    phd_rules=(
        _rule(
            "poly-swift-force",
            Severity.MEDIUM,
            "try!/as! force operation can crash at runtime",
            r"\btry!\s|\bas!\s",
        ),
        _rule(
            "poly-fatal",
            Severity.MEDIUM,
            "fatalError() aborts the process",
            r"\bfatalError\s*\(",
        ),
        _rule(
            "poly-swift-unowned",
            Severity.INFO,
            "unowned crashes if the referent is deallocated — "
            "prefer weak unless lifetime is guaranteed",
            r"\bunowned\b",
        ),
        _rule(
            "poly-swift-iuo",
            Severity.MEDIUM,
            "implicitly unwrapped optional (T!) — hidden force-unwrap "
            "on every access",
            r"^(?!.*@IBOutlet)[^\n]*\b(?:var|let)\s+\w+\s*:\s*"
            r"[A-Z][\w.<>\[\], ]*?!(?=\s*$|\s*=[^=]|\s*\{)",
            re.M,
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "print left in source",
            r"\bprint\s*\(",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.swift.phd import run

    return run
