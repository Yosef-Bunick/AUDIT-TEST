"""dart rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import EMPTY_CATCH, UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="dart",
    extensions=(".dart",),
    # Dart marks privacy with a leading underscore.
    defs=(
        _defp(
            r"(?P<name>_[A-Za-z]\w*)\s*\([^;=]*\)\s*(?:async\s*)?(?:\*\s*)?\{",
        ),
    ),
    phd_rules=(EMPTY_CATCH,),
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
