"""lua rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="lua",
    extensions=(".lua",),
    defs=(_defp(r"local\s+function\s+(?P<name>[A-Za-z_]\w*)\s*\("),),
    phd_rules=(
        _rule(
            "poly-dynamic-exec",
            Severity.HIGH,
            "load/loadstring executes dynamic code — injection risk",
            r"\bload(string)?\s*\(",
        ),
        _rule(
            "poly-shell",
            Severity.MEDIUM,
            "os.execute runs a shell command",
            r"\bos\.execute\s*\(",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "print left in source",
            r"\bprint\s*\(",
        ),
        _rule(
            "poly-unbounded-loop",
            Severity.INFO,
            "unbounded loop — ensure it has an exit condition",
            r"\bwhile\s+true\b",
        ),
    ),
)
