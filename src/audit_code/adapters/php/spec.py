"""php rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import EMPTY_CATCH, SHELL_EXEC, UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="php",
    extensions=(".php",),
    defs=(_defp(r"private\s+function\s+(?P<name>[A-Za-z_]\w*)\s*\("),),
    phd_rules=(
        EMPTY_CATCH,
        _rule(
            "poly-dynamic-exec",
            Severity.HIGH,
            "eval executes dynamic code — injection risk",
            r"\beval\s*\(",
        ),
        _rule(
            "poly-broad-catch",
            Severity.MEDIUM,
            "catches a very broad exception type",
            r"catch\s*\(\s*\\?(Exception|Throwable)\b",
        ),
        SHELL_EXEC,
        _rule(
            "poly-php-loose-eq",
            Severity.MEDIUM,
            "== loose comparison ('0' == 0 is true) — use ===",
            r"(?<![=!<>])==(?!=)(?!\s*null\b)",
        ),
        _rule(
            "poly-php-sql-interp",
            Severity.HIGH,
            "variable interpolated/concatenated into an SQL query — "
            "use prepared statements with bound parameters",
            r"(?:->\s*(?:query|exec|prepare)\s*\(|\b(?:mysqli|mysql|pg)_query\s*\()"
            r"(?:[^;\n]*?\"[^\"\n]*\$\w+|[^;\n]*?['\"]\s*\.\s*\$\w+)",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "var_dump/print_r debug output left in source",
            r"\b(var_dump|print_r|var_export)\s*\(",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.php.phd import run

    return run
