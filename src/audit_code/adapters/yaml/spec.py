"""yaml rules for the portable polyglot engine (wiring / phd / runtime)."""

import re

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="yaml",
    extensions=(".yaml", ".yml"),
    supports_wiring=False,
    phd_rules=(
        _rule(
            "poly-k8s-run-as-root",
            Severity.HIGH,
            "container may run as root — set securityContext.runAsNonRoot: true "
            "and specify runAsUser",
            r"(?s)containers:\s*[-\s]\s*name:.*?(?=containers:|$)"
            r"(?!.*?securityContext:\s*\n\s*runAsNonRoot:\s*true)",
        ),
        _rule(
            "poly-k8s-latest-tag",
            Severity.MEDIUM,
            "container image uses :latest tag or no tag — "
            "non-reproducible deploys, pin to a digest or versioned tag",
            r"image:\s*[^\s:]+\s*(?:$|:(?:latest\s*$|$))",
            re.M,
        ),
        _rule(
            "poly-k8s-privileged",
            Severity.HIGH,
            "privileged: true — container has full host access",
            r"privileged:\s*true",
        ),
    ),
)
