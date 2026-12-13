"""go rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

_DEFER_IN_LOOP = _rule(
    "poly-defer-in-loop",
    Severity.MEDIUM,
    "defer inside a loop — resources accumulate, defers run after the function returns",
    r"(?s)\b(for|range)\b.*?\n.*?\bdefer\b",
)


_GO_GOTO = _rule(
    "poly-go-goto",
    Severity.MEDIUM,
    "goto statement — unstructured control flow, use loops or early returns",
    r"\bgoto\b",
)


SPEC = LangSpec(
    language="go",
    extensions=(".go",),
    defs=(
        # Unexported (lowercase-initial) funcs only; capitalised = exported API.
        _defp(r"func\s+(?P<name>[a-z]\w*)\s*\("),
        _defp(r"func\s+\([^)]*\)\s+(?P<name>[a-z]\w*)\s*\("),
    ),
    phd_rules=(
        _rule(
            "poly-empty-errcheck",
            Severity.MEDIUM,
            "error checked but body is empty — the error is ignored",
            r"if\s+err\s*!=\s*nil\s*\{\s*\}",
        ),
        _DEFER_IN_LOOP,
        _GO_GOTO,
        _rule(
            "poly-go-mutex-value",
            Severity.MEDIUM,
            "sync.Mutex/WaitGroup passed by value — the copy is a separate lock",
            r"func\s[^\n{]*\([^)]*[^*\s(][ \t]+sync\.(?:Mutex|RWMutex|WaitGroup)\s*[,)]",
        ),
        _rule(
            "poly-go-timeafter-select-loop",
            Severity.MEDIUM,
            "time.After in a select loop — a new timer per iteration, "
            "not GC'd until it fires",
            r"(?s)\bfor\b[^\n]*\{.{0,400}?\bselect\s*\{.{0,300}?<-\s*time\.After\s*\(",
        ),
    ),
    runtime_rules=(
        UNBOUNDED,
        _rule(
            "poly-go-empty-interface",
            Severity.INFO,
            "interface{} — use `any` (Go 1.18+)",
            r"\binterface\s*\{\s*\}",
        ),
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.go.phd import run

    return run
