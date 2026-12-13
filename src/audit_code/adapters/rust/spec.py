"""rust rules for the portable polyglot engine (wiring / phd / runtime)."""

from audit_code.core.models import Severity
from audit_code.engines.polyglot.shared_rules import UNBOUNDED
from audit_code.engines.polyglot.types import LangSpec
from audit_code.engines.polyglot.types import defp as _defp
from audit_code.engines.polyglot.types import rule as _rule

_UNSAFE_RUST = _rule(
    "poly-rust-unsafe-block",
    Severity.HIGH,
    "unsafe block — bypasses Rust's memory safety guarantees",
    r"\bunsafe\s*\{",
)


SPEC = LangSpec(
    language="rust",
    extensions=(".rs",),
    defs=(_defp(r"fn\s+(?P<name>[A-Za-z_]\w*)\s*\(", public=r"\bpub\b"),),
    phd_rules=(
        _rule(
            "poly-rust-unwrap",
            Severity.MEDIUM,
            ".unwrap()/.expect() can panic — handle the Result/Option",
            r"\.unwrap\s*\(\s*\)|\.expect\s*\(",
        ),
        _rule(
            "poly-panic",
            Severity.MEDIUM,
            "panic!/unreachable! aborts the process",
            r"\b(panic|unreachable|todo|unimplemented)\s*!\s*\(",
        ),
        _UNSAFE_RUST,
        _rule(
            "poly-rust-expect-empty",
            Severity.MEDIUM,
            '.expect("") with an empty message — panics with no context',
            r'\.expect\s*\(\s*""\s*\)',
        ),
        _rule(
            "poly-rust-async-blocking",
            Severity.MEDIUM,
            "blocking call inside async fn — blocks the executor; "
            "use the async equivalent or spawn_blocking",
            r"(?s)\basync\s+fn\b[^{;]*\{.{0,600}?"
            r"\b(?:std::fs::\w+|thread::sleep|std::net::TcpStream::connect"
            r"|reqwest::blocking)",
        ),
    ),
    runtime_rules=(
        UNBOUNDED,
        _rule(
            "poly-rust-clone-in-loop",
            Severity.INFO,
            ".clone() inside a loop — allocates every iteration; hoist or borrow",
            r"(?s)\bfor\s[^{;\n]*\{[^{}]{0,300}?\.clone\s*\(",
        ),
    ),
)


def load_ast_check():
    """Import the tree-sitter rule pack on demand.

    A missing grammar wheel raises ModuleNotFoundError, which the engine
    records as a SKIP; any other import error is a broken pack and raises.
    """
    from audit_code.adapters.rust.phd import run

    return run
