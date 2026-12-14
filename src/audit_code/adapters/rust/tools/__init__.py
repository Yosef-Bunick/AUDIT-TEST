"""Rust tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.rust.tools import clippy, rustfmt

TOOLS = (
    Tool("clippy", "cargo clippy", clippy),
    Tool("rustfmt", "rustfmt", rustfmt),
)
