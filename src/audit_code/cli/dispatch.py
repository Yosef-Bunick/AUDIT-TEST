"""Entry point: pick the subcommand from argv and hand off to it."""

import sys

from audit_code.cli.audit import _expand_bare_words, build_audit_parser, run_audit
from audit_code.cli.commands.bottleneck import _handle_bottleneck
from audit_code.cli.commands.check import _handle_check, _handle_fix
from audit_code.cli.commands.focus import _handle_focus, _handle_ignore
from audit_code.cli.commands.gate import _gate_argv, build_gate_parser, run_gate_cmd
from audit_code.cli.commands.graph import _handle_callgraph, _handle_graph
from audit_code.cli.commands.profile import (
    _handle_compare,
    _handle_deadcode,
    _handle_profile,
)
from audit_code.cli.commands.prune import _handle_prune
from audit_code.cli.commands.scan import _handle_scan
from audit_code.core.audit_shared import force_utf8_streams


def _is_gate_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "gate"
    return False


def _force_utf8_output() -> None:
    force_utf8_streams()


def _is_focus_mode() -> bool:
    return "focus" in sys.argv


def _is_ignore_mode() -> bool:
    return "ignore" in sys.argv


def _is_check_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "check"
    return False


def _is_fix_mode() -> bool:
    return "surgeon" in sys.argv


def _is_profile_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "profile"
    return False


def _is_compare_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "compare"
    return False


def _is_scan_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "scan"
    return False


def _is_graph_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "graph"
    return False


def _is_callgraph_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "callgraph"
    return False


def _is_prune_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "prune"
    return False


def _is_deadcode_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a == "deadcode"
    return False


def _is_bottleneck_mode() -> bool:
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            return a in ("bottle", "bottleneck", "B")
    return False


def main():
    _force_utf8_output()
    if _is_gate_mode():
        gate_idx = next(i for i, a in enumerate(sys.argv) if a == "gate")
        sys.argv = sys.argv[:gate_idx] + sys.argv[gate_idx + 1 :]
        parser = build_gate_parser()
        args = parser.parse_args(_gate_argv(sys.argv[1:]))
        sys.exit(run_gate_cmd(args))
    elif _is_check_mode():
        _handle_check()
    elif _is_profile_mode():
        _handle_profile()
    elif _is_compare_mode():
        _handle_compare()
    elif _is_deadcode_mode():
        _handle_deadcode()
    elif _is_scan_mode():
        _handle_scan()
    elif _is_graph_mode():
        _handle_graph()
    elif _is_callgraph_mode():
        _handle_callgraph()
    elif _is_prune_mode():
        _handle_prune()
    elif _is_bottleneck_mode():
        _handle_bottleneck()
    elif _is_fix_mode():
        _handle_fix()
    elif _is_focus_mode():
        _handle_focus()
    elif _is_ignore_mode():
        _handle_ignore()
    else:
        _expand_bare_words()
        parser = build_audit_parser()
        args = parser.parse_args()
        sys.exit(run_audit(args))
