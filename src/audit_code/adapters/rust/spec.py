"""rust rules for the portable polyglot engine (wiring / phd / runtime)."""

from pathlib import Path

from audit_code.adapters.rust.source import mask_comments, mask_rules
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


def _local_defs(path: Path, text: str) -> list[tuple[str, int]]:
    from audit_code.adapters.rust.phd import local_defs

    return local_defs(path, text)


SPEC = LangSpec(
    language="rust",
    extensions=(".rs",),
    # Fallback for a missing grammar; local_defs also knows trait impls,
    # attributes and tests.
    defs=(_defp(r"fn\s+(?P<name>[A-Za-z_]\w*)\s*[(<]", public=r"\bpub\b"),),
    local_defs=_local_defs,
    mask=mask_comments,
    mask_rules=mask_rules,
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
