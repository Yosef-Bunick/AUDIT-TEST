"""`prune` - what one run needs for the chosen outputs."""

import sys


def _handle_prune() -> None:  # audit: ok (CLI entry point)
    """`prune --goal GLOB -- <command>` — what this run needs for these outputs."""
    from audit_code.engines.callgraph import exit_fast
    from audit_code.engines.prune import main as prune_main

    idx = sys.argv.index("prune")
    exit_fast(prune_main(sys.argv[idx + 1 :]))
