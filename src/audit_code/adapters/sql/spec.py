"""sql rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="sql",
    extensions=(".sql",),
    supports_wiring=False,
    phd_rules=(
        _rule(
            "poly-sql-delete-all",
            Severity.HIGH,
            "DELETE without a WHERE clause removes every row",
            r"(?is)\bdelete\s+from\s+[\w.\"'`]+\s*;",
        ),
        _rule(
            "poly-sql-update-all",
            Severity.HIGH,
            "UPDATE without a WHERE clause rewrites every row",
            r"(?is)\bupdate\s+[\w.\"'`]+\s+set\b(?:(?!\bwhere\b)[^;])*;",
        ),
        _rule(
            "poly-sql-drop",
            Severity.HIGH,
            "DROP TABLE / DROP DATABASE — irreversible data loss",
            r"(?i)\bdrop\s+(table|database)\b",
        ),
        _rule(
            "poly-sql-exec-injection",
            Severity.HIGH,
            "EXEC / sp_executesql with dynamic SQL — T-SQL injection risk, "
            "use sp_executesql with parameterized arguments",
            r"(?i)\b(?:EXEC\s*\(|sp_executesql\s+@?\w+|EXECUTE\s+@?\w+)",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-sql-select-star",
            Severity.INFO,
            "SELECT * — list columns explicitly",
            r"(?i)\bselect\s+\*",
        ),
    ),
)
