"""Luacheck integration — Lua linter."""

from audit_code.core._tool_runner import _run_tool


def run(target_root, timeout=300):
    return _run_tool(
        "luacheck",
        ["luacheck", ".", "--no-color"],
        "luacheck",
        target_root,
        timeout,
        violation_codes=None,
    )
