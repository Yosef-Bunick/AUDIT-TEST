"""kotlin rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import (
    BROAD_CATCH_JVM,
    EMPTY_CATCH,
    UNBOUNDED,
)
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="kotlin",
    extensions=(".kt", ".kts"),
    defs=(_defp(r"private\s+fun\s+(?P<name>[A-Za-z_]\w*)\s*\("),),
    phd_rules=(
        EMPTY_CATCH,
        BROAD_CATCH_JVM,
        _rule(
            "poly-kotlin-notnull",
            Severity.MEDIUM,
            "!! not-null assertion can throw NPE",
            r"[\w\)\]]\s*!!",
        ),
        _rule(
            "poly-kotlin-globalscope",
            Severity.MEDIUM,
            "GlobalScope coroutines outlive their caller — "
            "use a lifecycle-bound CoroutineScope",
            r"\bGlobalScope\s*\.",
        ),
        _rule(
            "poly-kotlin-job-in-builder",
            Severity.MEDIUM,
            "Job() passed to a coroutine builder breaks the parent-child "
            "cancellation chain",
            r"\b(?:launch|async|withContext)\s*\(\s*(?:Supervisor)?Job\s*\(\s*\)",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "println left in source",
            r"\bprintln\s*\(",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.kotlin.phd import run

    return run
