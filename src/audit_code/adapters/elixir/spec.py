"""elixir rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="elixir",
    extensions=(".ex", ".exs"),
    defs=(_defp(r"\bdefp\s+(?P<name>[a-z_]\w*)\b"),),
    phd_rules=(
        _rule(
            "poly-dynamic-exec",
            Severity.HIGH,
            "Code.eval executes dynamic code — injection risk",
            r"\bCode\.eval",
        ),
        _rule(
            "poly-atom-exhaustion",
            Severity.MEDIUM,
            "String.to_atom on external input can exhaust the atom table",
            r"\bString\.to_atom\s*\(",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "IO.inspect left in source",
            r"\bIO\.inspect\s*\(",
        ),
    ),
)
