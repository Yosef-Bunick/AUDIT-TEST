"""Entry point: pick the subcommand from argv and hand off to it."""

import sys

from audit_code.cli.args import command_index, command_words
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


def _command() -> str:
    """The first word that is not an option or an option's value."""
    return next((word for _i, word in command_words()), "")


def _is_gate_mode() -> bool:
    return _command() == "gate"


def _force_utf8_output() -> None:
    force_utf8_streams()


def _is_focus_mode() -> bool:
    return any(word == "focus" for _i, word in command_words())


def _is_ignore_mode() -> bool:
    return any(word == "ignore" for _i, word in command_words())


def _is_check_mode() -> bool:
    return _command() == "check"


def _is_fix_mode() -> bool:
    return any(word == "surgeon" for _i, word in command_words())


def _is_profile_mode() -> bool:
    return _command() == "profile"


def _is_compare_mode() -> bool:
    return _command() == "compare"


def _is_scan_mode() -> bool:
    return _command() == "scan"


def _is_graph_mode() -> bool:
    return _command() == "graph"


def _is_callgraph_mode() -> bool:
    return _command() == "callgraph"


def _is_prune_mode() -> bool:
    return _command() == "prune"


def _is_deadcode_mode() -> bool:
    return _command() == "deadcode"


def _is_bottleneck_mode() -> bool:
    return _command() in ("bottle", "bottleneck", "B")


def main():
    _force_utf8_output()
    if _is_gate_mode():
        gate_idx = command_index("gate")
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
