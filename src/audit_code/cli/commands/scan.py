"""`scan` command."""

import sys
from pathlib import Path

from audit_code.cli.args import command_index
from audit_code.core.models import EXIT_PASS


def _handle_scan() -> None:  # audit: ok (CLI entry point)
    """`scan <file> <line|start:end> [+N] [-N]` — show context around a line."""
    idx = command_index("scan")
    args = sys.argv[idx + 1 :]
    if not args or args[0] in ("help", "-H", "--help"):
        print(
            "scan — show context around a line or range\n\n"
            "  scan file.py 42               ±3 lines around line 42\n"
            "  scan file.py 42 +5            5 lines after\n"
            "  scan file.py 42 -5            5 lines before\n"
            "  scan file.py 42 +5 -2         5 after, 2 before\n"
            "  scan file.py 15:30            exact range (no context)\n"
        )
        sys.exit(0)

    if len(args) < 2:
        print("scan: need <file> and <line|start:end>", file=sys.stderr)
        sys.exit(2)

    filepath = Path(args[0])
    line_spec = args[1]
    before = after = 0
    json_out = False

    for a in args[2:]:
        if a == "--json":
            json_out = True
        elif a.startswith("+") and len(a) > 1 and a[1:].isdigit():
            after = int(a[1:])
        elif a.startswith("-") and len(a) > 1 and a[1:].isdigit():
            before = int(a[1:])

    if before == after == 0:
        before = after = 3  # default

    if not filepath.exists():
        print(f"scan: file not found: {filepath}", file=sys.stderr)
        sys.exit(2)

    lines = filepath.read_text(encoding="utf-8").splitlines()
    total = len(lines)

    if ":" in line_spec:
        parts = line_spec.split(":")
        start = int(parts[0])
        end = int(parts[1])
    else:
        start = end = int(line_spec)
        start = max(1, start - before)
        end = min(total, end + after)

    if start < 1 or end > total or start > end:
        print(f"scan: lines {start}-{end} out of range (1-{total})", file=sys.stderr)
        sys.exit(2)

    target_ln = int(line_spec.split(":")[0])
    if json_out:
        import json

        result = {
            "file": str(filepath),
            "target": target_ln,
            "start": start,
            "end": end,
            "total": total,
            "lines": {str(ln): lines[ln - 1] for ln in range(start, end + 1)},
        }
        print(json.dumps(result, ensure_ascii=False))
    else:
        width = len(str(end))
        for ln in range(start, end + 1):
            marker = "→" if ln == target_ln else " "
            print(f"  {marker} {ln:{width}}│{lines[ln - 1]}")

    sys.exit(EXIT_PASS)
