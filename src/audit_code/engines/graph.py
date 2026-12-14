"""graph.py — dependency graph tracer.

Traces import relationships between modules. Same vybe as scan:
+N steps forward (downstream), -N steps back (upstream).

Each language's import parsing lives in ``adapters/<lang>/imports.py`` and is
reached through the registry's ``imports`` hook; this module walks the tree,
links the files, and finds subprocess/FFI edges between languages.
"""

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from audit_code.core.models import AuditResult, AuditStatus

if TYPE_CHECKING:
    from audit_code.adapters._language import ImportSteps

# ── per-language import steps ─────────────────────────────────────────────


def _import_steps() -> "dict[str, tuple[str, ImportSteps]]":
    """Extension -> (language, ImportSteps) for every registered language."""
    from audit_code.adapters._registry import LANGUAGES

    return {
        ext: (lang.name, lang.imports)
        for lang in LANGUAGES
        if lang.imports is not None
        for ext in lang.imports.extensions
    }


# ── cross-language edge detection ─────────────────────────────────────────


def _cross_language_info() -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """Extension -> language name (dialects included), and every language's
    subprocess/FFI patterns, from the registry."""
    from audit_code.adapters._registry import LANGUAGES

    names: dict[str, str] = {}
    patterns: list[tuple[str, str, str]] = []
    for lang in LANGUAGES:
        if lang.imports is None:
            continue
        names.update(dict.fromkeys(lang.imports.extensions, lang.name))
        names.update(dict(lang.imports.dialects))
        patterns += lang.imports.cross_patterns
    return names, patterns


def _add_cross_language_edges(
    root: Path,
    graph: dict[str, set[str]],
    edge_types: dict[tuple[str, str], str],
    skip_dirs: set[str],
    all_exts: set[str],
) -> None:
    """Second pass: detect subprocess/FFI edges between files of different languages."""
    import os

    lang_names, cross_patterns = _cross_language_info()
    cross_exts = all_exts

    # Build lookup: filename (stem) → [relative paths]
    file_index: dict[str, list[str]] = {}
    for rel_path in graph:
        stem = Path(rel_path).stem
        file_index.setdefault(stem, []).append(rel_path)
        name = Path(rel_path).name
        file_index.setdefault(name, []).append(rel_path)

    # Also index files not in the graph (Rust, C, Go, etc.)
    for dirpath, dirnames, filenames in os.walk(os.fspath(root)):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fname in filenames:
            ext = Path(fname).suffix
            if ext in cross_exts:
                full = Path(dirpath) / fname
                try:
                    rp = full.relative_to(root).as_posix()
                except ValueError:
                    continue
                if rp not in graph:
                    graph.setdefault(rp, set())
                stem = Path(rp).stem
                file_index.setdefault(stem, []).append(rp)
                file_index.setdefault(Path(rp).name, []).append(rp)

    for dirpath, dirnames, filenames in os.walk(os.fspath(root)):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fname in filenames:
            ext = Path(fname).suffix
            if ext not in cross_exts:
                continue
            full = Path(dirpath) / fname
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue

            src_lang = lang_names.get(ext, "")
            try:
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            for pattern, edge_type, hint_lang in cross_patterns:
                for m in re.finditer(pattern, text):
                    found = None
                    if m.groups():
                        raw_cmd = m.group(1)
                        tokens = raw_cmd.split()
                        for token in tokens:
                            t = Path(token).name
                            if not t:
                                continue
                            for candidate in file_index.get(t, []):
                                tgt_lang = lang_names.get(Path(candidate).suffix, "")
                                if tgt_lang and tgt_lang != src_lang:
                                    found = candidate
                                    break
                            if found:
                                break
                            stem = Path(t).stem
                            for candidate in file_index.get(stem, []):
                                tgt_lang = lang_names.get(Path(candidate).suffix, "")
                                if tgt_lang and tgt_lang != src_lang:
                                    found = candidate
                                    break
                            if found:
                                break

                    if found:
                        graph.setdefault(rel, set()).add(found)
                        edge_types[(rel, found)] = edge_type
                    elif hint_lang:
                        virtual = f"[{src_lang}→{hint_lang}]"
                        graph.setdefault(rel, set()).add(virtual)
                        edge_types[(rel, virtual)] = edge_type


# ── graph builder ──────────────────────────────────────────────────────────


def build_graph(
    target_root: Path,
) -> tuple[dict[str, set[str]], dict[tuple[str, str], str]]:
    """Build adjacency and edge types.
    Returns (graph, edge_types) where edge_types maps (from, to) → 'import'|'subprocess'|'ffi'.
    """

    graph: dict[str, set[str]] = {}
    edge_types: dict[tuple[str, str], str] = {}
    skip = {".venv", "venv", "__pycache__", ".git", "node_modules", "dist", "build"}
    # build trees that mirror every source file (dune) and vendored switches
    skip |= {"_build", "_opam"}
    steps_by_ext = _import_steps()
    states: dict[str, dict] = {}

    # Resolvers return absolute paths; an absolute root keeps relative_to valid
    # even when the caller passes a relative --path.
    target_root = Path(target_root).resolve()

    for dirpath, dirnames, filenames in os.walk(os.fspath(target_root)):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fname in filenames:
            hit = steps_by_ext.get(Path(fname).suffix)
            if hit is None:
                continue
            lang, steps = hit
            full = Path(dirpath) / fname
            try:
                rel = full.relative_to(target_root).as_posix()
            except ValueError:
                continue
            resolved = set()
            state = states.setdefault(lang, {})
            for found in steps.resolve(full, target_root, skip, state):
                try:
                    resolved.add(Path(found).relative_to(target_root).as_posix())
                except ValueError:
                    continue
            graph[rel] = resolved
            for tgt in resolved:
                edge_types[(rel, tgt)] = "import"

    # Cross-language edges (subprocess, FFI)
    _add_cross_language_edges(target_root, graph, edge_types, skip, set(steps_by_ext))

    return graph, edge_types


# ── traversal ──────────────────────────────────────────────────────────────


def trace_upstream(graph: dict[str, set[str]], node: str, depth: int) -> dict:
    """BFS upstream: who imports this node, up to `depth` levels."""
    visited: dict[str, int] = {node: 0}
    queue = [(node, 0)]

    # Build reverse index
    imported_by: dict[str, set[str]] = {}
    for src, targets in graph.items():
        for tgt in targets:
            imported_by.setdefault(tgt, set()).add(src)

    while queue:
        current, dist = queue.pop(0)
        if dist >= depth:
            continue
        for caller in imported_by.get(current, set()):
            if caller not in visited:
                visited[caller] = dist + 1
                queue.append((caller, dist + 1))

    return visited


def trace_downstream(graph: dict[str, set[str]], node: str, depth: int) -> dict:
    """BFS downstream: what does this node import, up to `depth` levels."""
    visited: dict[str, int] = {node: 0}
    queue = [(node, 0)]

    while queue:
        current, dist = queue.pop(0)
        if dist >= depth:
            continue
        for target in graph.get(current, set()):
            if target not in visited:
                visited[target] = dist + 1
                queue.append((target, dist + 1))

    return visited


def format_tree(node: str, upstream: dict, downstream: dict, graph: dict) -> str:
    """Draw an ASCII tree showing upstream ← node → downstream."""
    lines = []

    # Upstream (callers)
    if len(upstream) > 1:
        up_nodes = sorted(
            [(n, d) for n, d in upstream.items() if n != node],
            key=lambda x: x[1],
        )
        for name, dist in up_nodes:
            prefix = (
                "    " * (dist - 1) + "┌── "
                if dist == 1
                else "    " * (dist - 1) + "├── "
            )
            lines.append(f"{prefix}{name}  (calls this)")

    # Current node
    lines.append(f"► {node}")

    # Downstream (imports)
    if len(downstream) > 1:
        down_nodes = sorted(
            [(n, d) for n, d in downstream.items() if n != node],
            key=lambda x: x[1],
        )
        for name, dist in down_nodes:
            prefix = (
                "    " * (dist - 1) + "└── "
                if dist == 1
                else "    " * (dist - 1) + "├── "
            )
            lines.append(f"{prefix}{name}")

    return "\n".join(lines)


# ── main entry ─────────────────────────────────────────────────────────────


def run(
    target_root: Path,
    module: str = "",
    forward: int = 2,
    back: int = 2,
    json_out: bool = False,
) -> AuditResult:
    """Main entry point for audit-test graph command."""

    graph, edge_types = build_graph(target_root)
    if module:
        # Normalize: accept "cli.py" or "src/audit_code/cli.py"
        candidates = [
            module,
            f"src/audit_code/{module}",
        ]
        node = None
        for c in candidates:
            if c in graph:
                node = c
                break
        if node is None:
            # Fuzzy: find any matching file
            for k in graph:
                if k.endswith(module) or module in k:
                    node = k
                    break
        if node is None:
            return AuditResult(
                audit_id="graph",
                status=AuditStatus.ERROR,
                stderr=f"module not found: {module}",
            )
    else:
        node = next(iter(graph)) if graph else ""

    upstream = trace_upstream(graph, node, back)
    downstream = trace_downstream(graph, node, forward)

    if json_out:
        import json as _json

        edges = []
        for src in {node} | set(upstream) | set(downstream):
            for tgt in graph.get(src, set()):
                if tgt in upstream or tgt in downstream or tgt == node or src == node:
                    etype = edge_types.get((src, tgt), "import")
                    edges.append({"from": src, "to": tgt, "type": etype})
        result = {
            "node": node,
            "upstream": sorted([n for n in upstream if n != node]),
            "downstream": sorted([n for n in downstream if n != node]),
            "edges": edges,
        }
        return AuditResult(
            audit_id="graph",
            status=AuditStatus.PASS,
            stdout=_json.dumps(result, indent=2, ensure_ascii=False),
        )

    tree = format_tree(node, upstream, downstream, graph)
    return AuditResult(
        audit_id="graph",
        status=AuditStatus.PASS,
        stdout=tree,
    )
