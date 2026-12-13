"""javascript rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import EMPTY_CATCH, UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

_DYN_EVAL = _rule(
    "poly-dynamic-exec",
    Severity.HIGH,
    "dynamic code execution (eval / new Function) — injection risk",
    r"\beval\s*\(|\bnew\s+Function\s*\(",
)


_CONSOLE_LOG = _rule(
    "poly-debug-leftover",
    Severity.INFO,
    "console.log left in source",
    r"\bconsole\.(log|debug)\s*\(",
)


_JS_XSS_DANGEROUS_HTML = _rule(
    "poly-js-xss-dangerous-html",
    Severity.HIGH,
    "dangerouslySetInnerHTML — React XSS vector, use a sanitizer instead",
    r"dangerouslySetInnerHTML",
)


_JS_XSS_INNERHTML = _rule(
    "poly-js-xss-innerhtml",
    Severity.HIGH,
    ".innerHTML assignment — DOM XSS vector, use textContent or sanitize",
    r"\.innerHTML\s*=",
)


_JS_STORAGE_TOKEN = _rule(
    "poly-js-storage-token",
    Severity.HIGH,
    "localStorage/sessionStorage storing sensitive data — prefer httpOnly cookies",
    r"""(?ix)
        (?:localStorage|sessionStorage)\.setItem\s*\(\s*
        [\"'](?:token|jwt|auth|access[_-]?token|refresh[_-]?token|
               secret|api[_-]?key|password|credential)
    """,
)


_JS_XSS_DOCUMENT_WRITE = _rule(
    "poly-js-xss-document-write",
    Severity.HIGH,
    "document.write() — DOM XSS vector, use DOM manipulation instead",
    r"document\.write\s*\(",
)


_JS_FETCH_NO_SIGNAL = _rule(
    "poly-js-fetch-no-signal",
    Severity.MEDIUM,
    "fetch() without AbortSignal — request can hang forever, add a timeout",
    r"""(?x)
        \bfetch\s*\(
        # `.` doesn't match newlines, so a plain `.*` lookahead is blind to
        # `signal:` sitting on a later line of a multi-line options object —
        # the common case once a formatter wraps the call. [\s\S] does match
        # newlines; bounded to 400 chars so an unrelated `signal` elsewhere
        # in a large file can't mask a real finding.
        (?![\s\S]{0,400}?\bsignal\b)
    """,
    # A local `fetch` binding shadows the global API for the whole
    # file: every bare fetch(...) then calls that wrapper, not the
    # network, so the rule does not apply anywhere in such a file.
    unless_file=r"\b(?:const|let|var|function\s*\*?)\s+fetch\b",
)


_JS_TIMER_STRING = _rule(
    "poly-js-timer-string",
    Severity.HIGH,
    "setTimeout/setInterval with string argument — eval-like code execution",
    r"(?:setTimeout|setInterval)\s*\(\s*['\"]",
)


_HARDCODED_URL = _rule(
    "poly-js-hardcoded-url",
    Severity.HIGH,
    "hardcoded https:// URL in JS bundle — use env var instead",
    r"https?://[a-zA-Z0-9.-]+(?:onrender|vercel|heroku|netlify|fly\.dev)\.\w{2,}/[^\s\"']*",
)


_JS_HOOK_CONDITIONAL = _rule(
    "poly-js-hook-conditional",
    Severity.MEDIUM,
    "React hook called inside a conditional — hooks must run in the same order every render",
    r"\bif\s*\([^)\n]*\)\s*\{?[^\n{}]*\buse[A-Z]\w*\s*\(",
)


_JS_PARSEINT_NO_RADIX = _rule(
    "poly-js-parseint-no-radix",
    Severity.MEDIUM,
    "parseInt() without a radix — '09' parses as 0 in some engines; pass 10",
    r"\bparseInt\s*\(\s*[^,()]+\)",
)


_JS_LOOSE_EQ = _rule(
    "poly-js-loose-eq",
    Severity.MEDIUM,
    "== type-coercing comparison ('' == 0 is true) — use ===",
    r"(?<![=!<>+\-*/%&|^])==(?!=)(?!\s*(?:null|undefined)\b)",
)


_TS_ANY = _rule(
    "poly-ts-any",
    Severity.INFO,
    "explicit `any` bypasses the type checker",
    r":\s*any\b|\bas\s+any\b",
)


_MONGO_INJECTION = _rule(
    "poly-mongo-injection",
    Severity.HIGH,
    "MongoDB $where/$eval with dynamic input — NoSQL injection risk, "
    "use $expr with parameterized aggregation instead",
    r"\$(?:where|eval)\s*:\s*(?!\s*(?:\"\"|''|true|false|null|[\d.-]+\s*[},]))",  # skips empty/literal
)


_MONGO_INJECTION_PY = _rule(
    "poly-mongo-injection",
    Severity.HIGH,
    "MongoDB $where/$eval/db.eval in Python — NoSQL injection risk",
    r"""(?ix)
        (?:\$where|\$eval|db\.eval|database\.eval|\.eval\s*\()
        \s*[:=]\s*
    """,
)


_TS_ENUM_NUMERIC = _rule(
    "poly-ts-enum-numeric",
    Severity.INFO,
    "numeric enum — values serialize as numbers; prefer a string enum or union type",
    r"(?s)\benum\s+\w+\s*\{[^}\"']*\}",
)


_JS_REACTIVE_DESTRUCTURE = _rule(
    "poly-js-reactive-destructure",
    Severity.MEDIUM,
    "destructuring a reactive() object loses reactivity — use toRefs()",
    r"(?:const|let|var)\s*\{[^}\n]*\}\s*=\s*reactive\s*\(",
)


SPEC = LangSpec(
    language="javascript",
    extensions=(".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"),
    defs=(
        _defp(r"function\s+(?P<name>[A-Za-z_]\w*)\s*\(", public=r"\bexport\b"),
        _defp(r"class\s+(?P<name>[A-Za-z_]\w*)\b", public=r"\bexport\b"),
        _defp(
            r"(?:const|let)\s+(?P<name>[A-Za-z_]\w*)\s*=\s*(?:async\s*)?\(",
            public=r"\bexport\b",
        ),
    ),
    phd_rules=(
        EMPTY_CATCH,
        _DYN_EVAL,
        _JS_XSS_DANGEROUS_HTML,
        _JS_XSS_INNERHTML,
        _JS_STORAGE_TOKEN,
        _JS_XSS_DOCUMENT_WRITE,
        _JS_FETCH_NO_SIGNAL,
        _JS_TIMER_STRING,
        _HARDCODED_URL,
        _JS_HOOK_CONDITIONAL,
        _JS_PARSEINT_NO_RADIX,
        _JS_LOOSE_EQ,
        _TS_ANY,
        _TS_ENUM_NUMERIC,
        _JS_REACTIVE_DESTRUCTURE,
        _MONGO_INJECTION,
    ),
    runtime_rules=(_CONSOLE_LOG, UNBOUNDED),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.javascript.ast_rules import run

    return run
