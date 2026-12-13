"""ruby rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import SHELL_EXEC, UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="ruby",
    extensions=(".rb",),
    defs=(_defp(r"\bdef\s+(?P<name>[a-z_][\w]*[!?]?)\b"),),
    phd_rules=(
        _rule(
            "poly-dynamic-exec",
            Severity.HIGH,
            "eval executes dynamic code — injection risk",
            r"\beval\s*\(",
        ),
        _rule(
            "poly-broad-catch",
            Severity.MEDIUM,
            "rescue Exception / bare rescue catches everything",
            r"rescue\s+Exception\b|rescue\s*(?:=>|$)",
        ),
        SHELL_EXEC,
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.MEDIUM,
            "debugger breakpoint left in source (binding.pry / byebug)",
            r"\bbinding\.pry\b|\bbyebug\b",
        ),
        UNBOUNDED,
    ),
)
