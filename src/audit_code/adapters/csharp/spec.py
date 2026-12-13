"""csharp rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import (
    BROAD_CATCH_JVM,
    EMPTY_CATCH,
    HARD_EXIT,
    THREAD_SLEEP,
    UNBOUNDED,
)
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

SPEC = LangSpec(
    language="csharp",
    extensions=(".cs",),
    defs=(
        _defp(
            r"private\s+(?:static\s+)?(?:async\s+)?[A-Za-z_][\w<>\[\],.\s]*?\s+"
            r"(?P<name>[A-Za-z_]\w*)\s*\("
        ),
    ),
    phd_rules=(
        EMPTY_CATCH,
        BROAD_CATCH_JVM,
        THREAD_SLEEP,
        HARD_EXIT,
        _rule(
            "poly-cs-blocking-async",
            Severity.MEDIUM,
            ".Wait()/.Result on a Task — deadlock risk; await it instead",
            r"\.Wait\s*\(\s*\)|\.Result\b(?!\s*=[^=])"
            r"|\.GetAwaiter\s*\(\s*\)\s*\.GetResult\s*\(",
        ),
        _rule(
            "poly-cs-async-void",
            Severity.MEDIUM,
            "async void — exceptions are unobservable and crash the process; "
            "use async Task (UI event handlers excepted)",
            r"\basync\s+void\s+\w+\s*\(",
        ),
        _rule(
            "poly-cs-throw-ex",
            Severity.MEDIUM,
            "throw ex; resets the stack trace — use bare `throw;`",
            r"(?s)catch\s*\(\s*\w[\w.]*\s+(?P<ex>\w+)\s*\)\s*\{.{0,400}?"
            r"\bthrow\s+(?P=ex)\s*;",
        ),
    ),
    runtime_rules=(
        _rule(
            "poly-debug-leftover",
            Severity.INFO,
            "Console.WriteLine left in source",
            r"Console\.Write(Line)?\s*\(",
        ),
        UNBOUNDED,
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.csharp.phd import run

    return run
