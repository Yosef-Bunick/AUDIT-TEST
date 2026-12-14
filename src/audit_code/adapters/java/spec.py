"""java rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import (
    BROAD_CATCH_JVM,
    EMPTY_CATCH,
    HARD_EXIT,
    THREAD_SLEEP,
    UNBOUNDED,
)
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="java",
    extensions=(".java",),
    defs=(
        # Only private methods — public/protected are API we can't judge dead.
        _defp(
            r"private\s+(?:static\s+)?(?:final\s+)?[A-Za-z_][\w<>\[\],.\s]*?\s+"
            r"(?P<name>[A-Za-z_]\w*)\s*\("
        ),
    ),
    phd_rules=(
        EMPTY_CATCH,
        BROAD_CATCH_JVM,
        THREAD_SLEEP,
        HARD_EXIT,
        _rule(
            "poly-java-string-eq",
            Severity.MEDIUM,
            "== compares String references, not values — use .equals()",
            r'"\s*[=!]=(?!=)|(?<![=!<>])[=!]=\s*"',
        ),
        _rule(
            "poly-java-legacy-date",
            Severity.MEDIUM,
            "legacy java.util date API — thread-unsafe; use java.time",
            r"\bnew\s+(?:Date|SimpleDateFormat|GregorianCalendar)\s*\("
            r"|\bCalendar\.getInstance\s*\(",
        ),
        _rule(
            "poly-java-optional-field",
            Severity.MEDIUM,
            "Optional as a field — Optional is for return values only",
            r"(?:private|protected|public)\s+(?:static\s+)?(?:final\s+)?"
            r"Optional<[^>\n]*>\s+\w+\s*[=;]",
        ),
        _rule(
            "poly-java-field-injection",
            Severity.MEDIUM,
            "@Autowired field injection — prefer constructor injection",
            r"@(?:Autowired|Inject)\b\s*(?:\r?\n\s*)?(?:private|protected|public)\b",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "System.out.println left in source",
            r"System\.(out|err)\.print(ln)?\s*\(",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.java.phd import run

    return run
