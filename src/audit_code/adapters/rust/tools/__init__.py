"""Rust tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.rust.tools import cargo_osv, clippy, rust_coverage, rustfmt

TOOLS = (
    Tool("clippy", "cargo clippy", clippy),
    Tool("rustfmt", "rustfmt", rustfmt),
    Tool("cargo-osv", "Cargo.lock advisory scan (OSV)", cargo_osv),
    Tool("rust-coverage", "Rust functions never run (cargo llvm-cov)", rust_coverage),
)
