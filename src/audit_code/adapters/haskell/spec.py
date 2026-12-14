"""haskell rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="haskell",
    extensions=(".hs",),
    # Module-export detection is unreliable via regex; skip wiring.
    supports_wiring=False,
    phd_rules=(
        _rule(
            "poly-haskell-unsafe",
            Severity.HIGH,
            "unsafePerformIO breaks referential transparency",
            r"\bunsafePerformIO\b",
        ),
        _rule(
            "poly-partial",
            Severity.MEDIUM,
            "partial function (undefined / fromJust) can crash",
            r"\bundefined\b|\bfromJust\b",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "Debug.Trace left in source",
            r"\bDebug\.Trace\b|\btrace\s+",
        ),
        UNBOUNDED,
    ),
)
