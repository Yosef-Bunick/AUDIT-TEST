"""Rules shared across languages.

``SHARED_PHD`` / ``SHARED_RUNTIME`` run on every language's raw source; the
others are referenced by two or more language specs. A rule only one
language uses lives in that language's ``adapters/<lang>/spec.py``.
"""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.types import rule as _rule

TODO = _rule(
    "poly-todo",
    Severity.INFO,
    "debt marker (TODO/FIXME/XXX/HACK)",
    r"(?://|#|/\*|\(\*|--|;;?)\s*(TODO|FIXME|XXX|HACK)\b",
)


# Hardcoded secret: a non-trivial literal assigned to a secret-ish name,
# excluding obvious env lookups / empty placeholders. MEDIUM (false-positive
# prone across languages), so it informs rather than blocks.
SECRET = _rule(
    "poly-secret",
    Severity.MEDIUM,
    "possible hardcoded secret (assign from a config/env source instead)",
    r"""(?ix)
        \b(api[_-]?key|secret|passwd|password|token|access[_-]?key|
           private[_-]?key|client[_-]?secret)
        \s*[:=]\s*
        (["'])(?!\s*$)
        (?!.*(env|process\.|getenv|os\.environ|\$\{|<|xxx|changeme|placeholder))
        [^"']{6,}\2
    """,
)


SHARED_RUNTIME = (TODO,)


SHARED_PHD = (SECRET,)


EMPTY_CATCH = _rule(
    "poly-empty-catch",
    Severity.HIGH,
    "empty catch block silently swallows the error",
    r"catch\s*(\([^)]*\))?\s*\{\s*\}",
)


# Handles `while (true)`, `while(1)`, `while true`, and `for (;;)`.
UNBOUNDED = _rule(
    "poly-unbounded-loop",
    Severity.INFO,
    "unbounded loop — ensure it has an exit condition",
    r"\bwhile\s*\(?\s*(?:true|1)\b|for\s*\(\s*;\s*;\s*\)",
)


BROAD_CATCH_JVM = _rule(
    "poly-broad-catch",
    Severity.MEDIUM,
    "catches a very broad exception type",
    r"catch\s*\(\s*(?:\w+\s*:\s*)?(Exception|Throwable|RuntimeException|Error)\b",
)


SHELL_EXEC = _rule(
    "poly-shell-exec",
    Severity.HIGH,
    "shell command execution — injection risk, prefer subprocess/exec with args",
    r"\b(?:system|exec|shell_exec|popen)\s*\(",
)


THREAD_SLEEP = _rule(
    "poly-thread-sleep",
    Severity.MEDIUM,
    "Thread.sleep() in request handler — blocks the thread pool, use async instead",
    r"\bThread\.sleep\s*\(|\bThread\.Sleep\s*\(",
)


HARD_EXIT = _rule(
    "poly-hard-exit",
    Severity.MEDIUM,
    "System.exit() / Environment.Exit() — hard shutdown, prefer graceful termination",
    r"\b(?:System\.exit|Environment\.Exit)\s*\(",
)
