"""`graph` / `callgraph` - import graph and call graph commands."""

import sys

from audit_code.cli.args import _pop_path_arg, command_index
from audit_code.core.models import EXIT_PASS
from audit_code.core.project import find_target_root
from audit_code.engines.extras import warn_missing


def _handle_graph() -> None:  # audit: ok (CLI entry point)
    """`graph <file> [+N] [-N] [--json] [--path DIR]` — trace import dependencies."""
    idx = command_index("graph")
    args, root = _pop_path_arg(sys.argv[idx + 1 :])
    if not args or args[0] in ("help", "-H", "--help"):
        print(
            "graph — trace import dependencies around a module\n\n"
            "  graph cli.py                   ±2 steps (default)\n"
            "  graph cli.py +5                5 downstream (what it imports)\n"
            "  graph cli.py -3                3 upstream (what imports it)\n"
            "  graph cli.py +5 -3             5 forward, 3 back\n"
            "  graph cli.py +5 -3 --json      machine-readable for agents\n"
            "  graph cli.py --def main        intra-file call graph around main()\n"
            "  graph cli.py --def main +3 -2  callees/callers of main(), 3 fwd 2 back\n"
            "  graph cli.py --path DIR        graph another project (default: cwd)\n"
        )
        sys.exit(0)

    if len(args) < 1:
        print("graph: need <file>", file=sys.stderr)
        sys.exit(2)

    module = args[0]
    forward = back = 2
    json_out = False
    def_name = ""

    rest = args[1:]
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--json":
            json_out = True
        elif a == "--def" and i + 1 < len(rest):
            def_name = rest[i + 1]
            i += 1
        elif a.startswith("+") and len(a) > 1 and a[1:].isdigit():
            forward = int(a[1:])
        elif a.startswith("-") and len(a) > 1 and a[1:].isdigit():
            back = int(a[1:])
        i += 1

    target = find_target_root(root)
    warn_missing(target)
    from audit_code.core.models import AuditStatus

    if def_name:
        from audit_code.engines.defgraph import run as defgraph_run

        result = defgraph_run(
            target, module, def_name, forward=forward, back=back, json_out=json_out
        )
    else:
        from audit_code.engines.graph import run as graph_run

        result = graph_run(
            target, module, forward=forward, back=back, json_out=json_out
        )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    sys.exit(EXIT_PASS if result.status == AuditStatus.PASS else 2)


def _handle_callgraph() -> None:  # audit: ok (CLI entry point)
    """`callgraph [--callers X | --callees X | --from-traceback F ...]`."""
    from audit_code.engines.callgraph import exit_fast
    from audit_code.engines.callgraph import main as callgraph_main

    idx = command_index("callgraph")
    exit_fast(callgraph_main(sys.argv[idx + 1 :]))
