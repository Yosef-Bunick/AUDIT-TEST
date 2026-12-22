"""`profile` / `compare` / `deadcode` - project profiler commands."""

import sys

from audit_code.cli.args import _emit, _split_path_json, command_index
from audit_code.core.config import load_project_config
from audit_code.core.models import EXIT_PASS
from audit_code.core.project import find_target_root
from audit_code.engines.extras import warn_missing
from audit_code.engines.profiler import (
    classify_dead_symbols,
    compare_projects,
    profile_project,
)


def _profile_summary(name: str, prof: dict) -> str:
    s, a, p = prof["structure"], prof["architecture"], prof["performance"]
    lines = [
        f"{name}",
        f"  files {s['file_count']}  loc {s['loc']}  "
        f"funcs {s['function_count']} (pub {s['public_function_count']})  "
        f"classes {s['class_count']}  loops {s['loop_count']}",
        f"  parse {prof['metrics']['parse_seconds']}s  "
        f"compute_ops {p['compute_ops']}  speed {p['estimated_speed']}  "
        f"{'monolith' if a['is_monolith'] else 'modular'}",
    ]
    if a["pipeline_stages"]:
        lines.append(f"  stages: {', '.join(a['pipeline_stages'])}")
    for group, hits in prof["capabilities"].items():
        if hits:
            lines.append(f"  {group}: {', '.join(hits)}")
    return "\n".join(lines)


def _handle_profile() -> None:  # audit: ok (CLI entry point)
    """`profile [--path DIR] [--json FILE]` — profile one project."""
    idx = command_index("profile")
    args = sys.argv[idx + 1 :]
    if args and args[0] in ("help", "-H", "--help"):
        print(
            "profile — single-pass project profile (structure, cost, "
            "capabilities)\n\n"
            "  profile                 profile the current directory\n"
            "  profile --path <dir>    profile another project\n"
            "  profile --json <file>   write the full profile as JSON\n\n"
            "Domain vocabulary is config-driven via [profile] in "
            "audit-code.toml; with no config only generic signals are reported."
        )
        sys.exit(0)
    root, json_file, _ = _split_path_json(args)
    target = find_target_root(root)
    cfg = load_project_config(target)
    warn_missing(target)
    prof = profile_project(target, config=cfg)
    _emit(prof, json_file, _profile_summary(target.name, prof))
    sys.exit(EXIT_PASS)


def _compare_table(results: dict[str, dict]) -> str:
    """Render a compact comparison table across profiled projects.

    Adds an ``AHIGH`` column (wiring+phd HIGH findings) when audit counts were
    collected via ``compare --audit``.
    """
    has_audit = any("audit" in prof for prof in results.values())
    audit_col = f" {'AHIGH':>6}" if has_audit else ""
    header = (
        f"{'project':<24} {'loc':>7} {'funcs':>6} {'cls':>4} "
        f"{'loops':>6} {'parse':>7} {'ops':>5} {'speed':>7}{audit_col}  arch"
    )
    rows = [header, "-" * len(header)]
    for name, prof in results.items():
        s, a, p = prof["structure"], prof["architecture"], prof["performance"]
        if has_audit:
            total = prof.get("audit", {}).get("total_high", "-")
            audit_cell = f" {total:>6}"
        else:
            audit_cell = ""
        rows.append(
            f"{name[:24]:<24} {s['loc']:>7} {s['function_count']:>6} "
            f"{s['class_count']:>4} {s['loop_count']:>6} "
            f"{prof['metrics']['parse_seconds']:>7} {p['compute_ops']:>5} "
            f"{p['estimated_speed']:>7}{audit_cell}  "
            f"{'monolith' if a['is_monolith'] else 'modular'}"
        )
    return "\n".join(rows)


def _handle_compare() -> None:  # audit: ok (CLI entry point)
    """`compare [--path ROOT] [--skip a,b] [--json FILE]` — profile subdirs."""
    idx = command_index("compare")
    args = sys.argv[idx + 1 :]
    if args and args[0] in ("help", "-H", "--help"):
        print(
            "compare — profile every subproject under a root for ranking\n\n"
            "  compare                 compare subdirs of the current directory\n"
            "  compare --path <root>   compare subdirs of another root\n"
            "  compare --skip a,b      ignore named subdirs\n"
            "  compare --audit         also run wiring+phd HIGH counts (slow)\n"
            "  compare --json <file>   write all profiles as JSON"
        )
        sys.exit(0)
    skip = ""
    include_audit = False
    filtered: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--skip":
            skip = args[i + 1] if i + 1 < len(args) else ""
            i += 2
            continue
        if args[i] == "--audit":
            include_audit = True
            i += 1
            continue
        filtered.append(args[i])
        i += 1
    root, json_file, _ = _split_path_json(filtered)
    target = find_target_root(root)
    cfg = load_project_config(target)
    warn_missing(target)
    results = compare_projects(target, skip, config=cfg, include_audit=include_audit)
    if not results:
        print(f"no subprojects found under {target}")
        sys.exit(EXIT_PASS)
    _emit(results, json_file, _compare_table(results))
    sys.exit(EXIT_PASS)


def _deadcode_summary(result: dict) -> str:
    """Human summary of classified dead symbols, critical bucket first."""
    lines = [f"dead code: {result['summary']}"]
    labels = [
        ("critical", "CRITICAL (missing features)"),
        ("utility", "utility (likely harmless)"),
        ("other", "other (verify manually)"),
    ]
    for key, label in labels:
        items = result.get(key, [])
        if not items:
            continue
        lines.append(f"  {label}:")
        for it in items:
            loc = f"{it.get('file')}:{it.get('line')}"
            lines.append(f"    {it['name']:32} {loc}")
    return "\n".join(lines)


def _handle_deadcode() -> None:  # audit: ok (CLI entry point)
    """`deadcode [--path DIR] [--json FILE]` — classify wiring's dead symbols."""
    idx = command_index("deadcode")
    args = sys.argv[idx + 1 :]
    if args and args[0] in ("help", "-H", "--help"):
        print(
            "deadcode — classify the wiring audit's dead symbols by impact\n"
            "(Python plus every portable-wiring language: Go, Rust, OCaml, ...)\n\n"
            "  deadcode                 classify dead symbols in the cwd\n"
            "  deadcode --path <dir>    classify another project\n"
            "  deadcode --json <file>   write the classification as JSON\n\n"
            "Critical vs utility buckets are config-driven via [profile] "
            "pipeline_verbs / utility_markers in audit-code.toml."
        )
        sys.exit(0)
    root, json_file, _ = _split_path_json(args)
    target = find_target_root(root)
    cfg = load_project_config(target)
    from audit_code.adapters.python.wiring import collect_dead_symbols
    from audit_code.engines.polyglot import engine as polyglot

    wanted = [
        str(lang).lower() for lang in (cfg.get("audit", {}).get("languages") or [])
    ]
    langs = None if not wanted or "auto" in wanted else wanted
    # Python's ast-based wiring plus the portable scan for every other language
    dead = collect_dead_symbols(target) + polyglot.collect_dead_symbols(target, langs)
    result = classify_dead_symbols(target, dead, config=cfg)
    _emit(result, json_file, _deadcode_summary(result))
    sys.exit(EXIT_PASS)
