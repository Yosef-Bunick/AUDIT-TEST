"""scala rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="scala",
    extensions=(".scala", ".sc"),
    defs=(_defp(r"private\s+def\s+(?P<name>[A-Za-z_]\w*)\s*[\(\[:]"),),
    phd_rules=(
        _rule(
            "poly-scala-null",
            Severity.MEDIUM,
            "null used — prefer Option",
            r"(?<![\w.])null(?![\w])",
        ),
        _rule(
            "poly-scala-cast",
            Severity.MEDIUM,
            "asInstanceOf can throw ClassCastException",
            r"\.asInstanceOf\s*\[",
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
