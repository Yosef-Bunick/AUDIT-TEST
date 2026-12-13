"""zig rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="zig",
    extensions=(".zig",),
    defs=(_defp(r"fn\s+(?P<name>[A-Za-z_]\w*)\s*\(", public=r"\bpub\b"),),
    phd_rules=(
        _rule(
            "poly-panic",
            Severity.MEDIUM,
            "@panic / catch unreachable aborts the process",
            r"@panic\s*\(|catch\s+unreachable\b",
        ),
    ),
    runtime_rules=(UNBOUNDED,),
)
