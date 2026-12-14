"""css rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="css",
    extensions=(".css", ".scss", ".less", ".sass"),
    # Stylesheets have no call graph; wiring does not apply.
    supports_wiring=False,
    runtime_rules=(
        _rule(
            "poly-css-important",
            Severity.INFO,
            "!important — specificity escalation; prefer a more specific selector",
            r"!\s*important\b",
        ),
        _rule(
            "poly-css-high-zindex",
            Severity.INFO,
            "z-index >= 100 — stacking-context escalation; define a z-scale",
            r"(?i)z-index\s*:\s*\d{3,}",
        ),
    ),
)
