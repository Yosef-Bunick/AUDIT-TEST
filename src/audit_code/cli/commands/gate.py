"""`gate` - judge only the working-tree diff vs HEAD."""

import argparse

from audit_code.core.project import find_target_root
from audit_code.engines.gate import run_gate as gate_main


def build_gate_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit-code gate",
        description="Judge ONLY the working-tree diff vs HEAD",
    )
    parser.add_argument("--path", "-p", default=None, help="Path to project")
    parser.add_argument(
        "--fast", action="store_true", help="Skip mutation testing (G4)"
    )
    parser.add_argument(
        "--no-static", action="store_true", help="Skip static baseline diff (G1)"
    )
    parser.add_argument(
        "--kill",
        type=int,
        default=60,
        metavar="PCT",
        help="Required mutant kill percentage (default: 60)",
    )
    sev = parser.add_mutually_exclusive_group()
    sev.add_argument(
        "--high", action="store_true", help="Only HIGH severity in G1 (default)"
    )
    sev.add_argument("--medium", action="store_true", help="HIGH + MEDIUM in G1")
    sev.add_argument("--info", action="store_true", help="All findings in G1")
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Full detail output"
    )
    return parser


def run_gate_cmd(args: argparse.Namespace) -> int:
    print(
        "\N{RABBIT}  github.com/Yosef-Bunick/AUDIT-TEST — audit-test by Yosef Bunick  \N{RABBIT}"
    )
    target_root = find_target_root(args.path)
    severity = None if args.info else ("MEDIUM" if args.medium else "HIGH")
    return gate_main(
        target_root,
        fast=args.fast,
        no_static=args.no_static,
        kill_pct=args.kill,
        severity=severity,
        verbose=args.verbose,
    )


# Bare words the README documents for the gate (`gate fast`, `gate medium`).
_GATE_WORDS = {
    "fast": "--fast",
    "high": "--high",
    "medium": "--medium",
    "info": "--info",
}


def _gate_argv(argv: list[str]) -> list[str]:
    """Map the gate's bare-word shortcuts to flags (values after -p are kept)."""
    out: list[str] = []
    for i, a in enumerate(argv):
        prev = argv[i - 1] if i else ""
        out.append(a if prev in ("--path", "-p", "--kill") else _GATE_WORDS.get(a, a))
    return out
