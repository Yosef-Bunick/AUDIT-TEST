"""prune.py — what does THIS command actually need to make THESE outputs?

`deadcode` asks "does anything use this?". prune asks a narrower question:
for one real command (e.g. ``python main.py render --method gap --strokes``)
and the output files you care about (the goals), which files, functions and
lines did the work that ended up in those outputs — and which ran but only
fed side outputs, or never ran at all.

Two phases:

  1. record   run the command under prune_trace.py (separate process, the
              target's own interpreter): executed lines, runtime call
              edges, every file read/written with the project call stack.
  2. slice    a backward walk from the statements that wrote the goal files,
              over the target's AST, restricted to lines that executed:
                - data:     a needed statement's names -> the statements in
                            scope that assign (or mutate) them
                - control:  enclosing if/for/while/with/except headers
                - calls:    runtime edges -> the callee's return statements
                            and its side effects on parameters/self/globals
                - attrs:    ``x.foo`` -> every executed ``.foo = ...``
                - imports:  ``from m import f`` -> f's definition in m
                - stack:    every caller frame on the way to a goal write

Output: KEEP / CUT per file, per function (needed, ran-but-not-needed, never
ran) and the executed-but-not-needed lines inside needed functions, plus the
data files the slice reads (inputs you must ship, or produce with another
run) and the side outputs nobody asked for.

Rough draft — see docs/prune.md for the design, known limits and roadmap.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections import defaultdict, deque
from pathlib import Path

from audit_code.core.audit_shared import (
    SKIP_PARTS,
    configured_encoding,
    force_utf8_streams,
    should_audit,
    utf8_subprocess_env,
)
from audit_code.core.paths import script_path

# Library entry points that write files from C (no Python open() to catch),
# and call shapes that write or print without changing their arguments.
# Generic library names only; override in audit-code.toml [prune].
DEFAULTS: dict = {
    "writers": [
        "cv2.imwrite",
        "imageio.imwrite",
        "imageio.v2.imwrite",
        "imageio.v3.imwrite",
        "tifffile.imwrite",
    ],
    "non_mutating": [
        "print",
        "*.imwrite",
        "*.imshow",
        "*.save",
        "*.savez",
        "*.savez_compressed",
        "*.savefig",
        "*.dump",
        "*.write",
        "*.debug",
        "*.info",
        "*.warning",
        "*.error",
        "log",
        "*.log",
    ],
    "timeout": 0,
}

_PY_NAMES = ("python", "python3", "py", "python.exe", "python3.exe", "py.exe")


def load_config(root: Path) -> dict:
    """DEFAULTS merged with the target's [prune] table."""
    from audit_code.core.config import load_project_config

    cfg = dict(DEFAULTS)
    cfg.update(load_project_config(root).get("prune", {}) or {})
    return cfg


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


# ── phase 1: record ─────────────────────────────────────────────────────────


def build_command(cmd: list[str], out: Path, root: Path, writers: list[str]):
    """argv that runs ``cmd`` under the tracer (keeps the user's interpreter)."""
    tracer = str(script_path("prune_trace"))
    if cmd and Path(cmd[0]).name.lower() in _PY_NAMES:
        exe, rest = cmd[0], cmd[1:]
    else:
        exe, rest = sys.executable, cmd
    return [exe, tracer, str(out), str(root), json.dumps(writers), "--", *rest]


def record(cmd: list[str], root: Path, cfg: dict) -> tuple[dict, int]:
    """Run ``cmd`` in ``root`` under the tracer; return (trace, exit code)."""
    with tempfile.TemporaryDirectory(prefix="audit-prune-") as tmp:
        out = Path(tmp) / "trace.json"
        argv = build_command(cmd, out, root, list(cfg["writers"]))
        timeout = int(cfg.get("timeout") or 0) or None
        proc = subprocess.run(
            argv, cwd=root, env=utf8_subprocess_env(), timeout=timeout
        )
        if not out.exists():
            return {"lines": {}, "edges": [], "io": []}, proc.returncode or 1
        return json.loads(out.read_text(encoding="utf-8")), proc.returncode


# ── phase 2: model of the source ────────────────────────────────────────────


class Unit:
    """One statement (or a compound statement's header) — the slicing atom."""

    __slots__ = (
        "id",
        "file",
        "node",
        "kind",
        "start",
        "end",
        "scope",
        "controllers",
        "defs",
        "uses",
        "attr_uses",
        "attr_defs",
        "mutates",
        "imports",
        "is_return",
        "call_text",
        "loads",
    )

    def __init__(self, uid, file, node, kind, start, end, scope, controllers):
        self.id, self.file, self.node, self.kind = uid, file, node, kind
        self.start, self.end = start, end
        self.scope, self.controllers = scope, controllers
        self.defs: set[str] = set()
        self.uses: set[str] = set()
        self.attr_uses: set[tuple[str, str]] = set()
        self.attr_defs: set[str] = set()
        self.mutates: set[str] = set()
        self.imports: list[tuple[str, str | None, str | None]] = []
        self.is_return = False
        self.call_text = ""
        self.loads: list[str] = []  # modules this statement executes (imports)


class Scope:
    """Module, class or function namespace."""

    __slots__ = (
        "kind",
        "name",
        "parent",
        "defs",
        "params",
        "globals",
        "def_unit",
        "units",
    )

    def __init__(self, kind, name, parent, def_unit=None):
        self.kind, self.name, self.parent, self.def_unit = kind, name, parent, def_unit
        self.defs: dict[str, list[Unit]] = defaultdict(list)
        self.params: set[str] = set()
        self.globals: set[str] = set()
        self.units: list[Unit] = []


def _target_names(t: ast.AST, u: Unit) -> None:
    """Fill defs/mutates/attr_defs/uses from an assignment target."""
    if isinstance(t, ast.Name):
        u.defs.add(t.id)
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts:
            _target_names(e, u)
    elif isinstance(t, ast.Starred):
        _target_names(t.value, u)
    elif isinstance(t, ast.Attribute):
        # obj.attr = v  -> defines .attr (followed through the attr index)
        u.attr_defs.add(t.attr)
        _expr_uses(t.value, u)
    elif isinstance(t, ast.Subscript):
        # x[i] = v / self.x[i] = v  -> mutates x in place
        _expr_uses(t.slice, u)
        _expr_uses(t.value, u)
        base = t.value
        while isinstance(base, ast.Subscript):
            base = base.value
        if isinstance(base, ast.Attribute):
            u.attr_defs.add(base.attr)
        elif isinstance(base, ast.Name):
            u.mutates.add(base.id)


def _expr_uses(node: ast.AST | None, u: Unit) -> None:
    """Names and (root, attr) pairs an expression reads."""
    if node is None:
        return
    stored: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, ast.Load):
                u.uses.add(n.id)
            else:
                stored.add(n.id)
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
            root = n.value
            while isinstance(root, (ast.Attribute, ast.Subscript, ast.Call)):
                root = root.func if isinstance(root, ast.Call) else root.value
            u.attr_uses.add((root.id if isinstance(root, ast.Name) else "", n.attr))
        elif isinstance(n, ast.NamedExpr):
            u.defs.add(n.target.id)
        elif isinstance(n, ast.arg):
            stored.add(n.arg)
    u.uses -= stored - u.defs  # comprehension / lambda locals


def _call_mutation(call: ast.Call, u: Unit) -> None:
    """An expression-statement call may change its arguments and receiver."""
    u.call_text = ast.unparse(call.func)
    cands = list(call.args) + [k.value for k in call.keywords]
    if isinstance(call.func, ast.Attribute):
        cands.append(call.func.value)
    for c in cands:
        while isinstance(c, ast.Starred):
            c = c.value
        if isinstance(c, ast.Name):
            u.mutates.add(c.id)
        elif isinstance(c, ast.Attribute):
            u.attr_defs.add(c.attr)
            base = c.value
            while isinstance(base, ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name):
                u.mutates.add(base.id)


class FileModel:
    """Units, scopes and line index for one source file."""

    def __init__(self, path: Path, rel: str, modname: str, text: str, next_id):
        self.path, self.rel, self.modname = path, rel, modname
        self.units: list[Unit] = []
        self.line_unit: dict[int, Unit] = {}
        self.funcs: dict[int, Unit] = {}  # code.co_firstlineno -> def unit
        self.func_scopes: dict[int, Scope] = {}  # def unit id -> its scope
        self.class_scopes: dict[int, Scope] = {}  # class unit id -> its body
        self._next = next_id
        self.module = Scope("module", modname, None)
        tree = ast.parse(text)
        self._body(tree.body, self.module, [])
        for u in self.units:  # innermost unit wins: later units are nested
            for ln in range(u.start, u.end + 1):
                cur = self.line_unit.get(ln)
                if cur is None or (cur.start <= u.start and u.end <= cur.end):
                    self.line_unit[ln] = u

    def _unit(self, node, kind, scope, ctl, start=None, end=None) -> Unit:
        start = start or node.lineno
        end = max(start, end or getattr(node, "end_lineno", start) or start)
        u = Unit(self._next(), self, node, kind, start, end, scope, list(ctl))
        self.units.append(u)
        scope.units.append(u)
        return u

    def _header(self, node, kind, scope, ctl) -> Unit:
        first_body = getattr(node, "body", None)
        end = first_body[0].lineno - 1 if first_body else node.lineno
        return self._unit(node, kind, scope, ctl, node.lineno, end)

    def _register(self, u: Unit, scope: Scope) -> None:
        target = self.module if (u.defs & scope.globals) else scope
        for name in u.defs | u.mutates:
            target.defs[name].append(u)

    def _body(self, stmts, scope: Scope, ctl: list[Unit]) -> None:
        for s in stmts:
            if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
                continue  # docstrings and bare constants do nothing
            self._stmt(s, scope, ctl)

    def _stmt(self, s, scope: Scope, ctl: list[Unit]) -> None:
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self._definition(s, scope, ctl)
        elif isinstance(s, (ast.If, ast.While, ast.For, ast.AsyncFor)):
            self._loop_or_branch(s, scope, ctl)
        elif isinstance(s, (ast.With, ast.AsyncWith)):
            u = self._header(s, "with", scope, ctl)
            for item in s.items:
                _expr_uses(item.context_expr, u)
                if item.optional_vars is not None:
                    _target_names(item.optional_vars, u)
            self._register(u, scope)
            self._body(s.body, scope, ctl + [u])
        elif isinstance(s, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            self._try(s, scope, ctl)
        elif isinstance(s, ast.Match):
            self._match(s, scope, ctl)
        else:
            self._simple(s, scope, ctl)

    def _definition(self, s, scope: Scope, ctl: list[Unit]) -> None:
        start = min([d.lineno for d in s.decorator_list] + [s.lineno])
        u = self._unit(s, "def", scope, ctl, start, s.body[0].lineno - 1)
        u.defs.add(s.name)
        for d in s.decorator_list:
            _expr_uses(d, u)
        if isinstance(s, ast.ClassDef):
            u.kind = "class"
            for b in s.bases + [k.value for k in s.keywords]:
                _expr_uses(b, u)
            self._register(u, scope)
            inner = Scope("class", s.name, scope, u)
            self.class_scopes[u.id] = inner
            self._body(s.body, inner, [])
            for name, us in inner.defs.items():
                scope_attrs = self.module.defs.setdefault(f".{name}", [])
                scope_attrs.extend(us)  # class attrs are reachable as x.name
            return
        for d in s.args.defaults + [d for d in s.args.kw_defaults if d]:
            _expr_uses(d, u)
        self._register(u, scope)
        inner = Scope("func", s.name, scope, u)
        a = s.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
            if arg is not None:
                inner.params.add(arg.arg)
        self.funcs[start] = u
        self.funcs.setdefault(s.lineno, u)
        self.func_scopes[u.id] = inner
        self._body(s.body, inner, [])

    def _loop_or_branch(self, s, scope: Scope, ctl: list[Unit]) -> None:
        kind = type(s).__name__.lower().replace("async", "")
        u = self._header(s, kind, scope, ctl)
        if isinstance(s, (ast.For, ast.AsyncFor)):
            _target_names(s.target, u)
            _expr_uses(s.iter, u)
        else:
            _expr_uses(s.test, u)
        self._register(u, scope)
        self._body(s.body, scope, ctl + [u])
        self._body(s.orelse, scope, ctl + [u])

    def _try(self, s, scope: Scope, ctl: list[Unit]) -> None:
        self._body(s.body, scope, ctl)
        for h in s.handlers:
            u = self._header(h, "except", scope, ctl)
            _expr_uses(h.type, u)
            if h.name:
                u.defs.add(h.name)
            self._register(u, scope)
            self._body(h.body, scope, ctl + [u])
        self._body(s.orelse, scope, ctl)
        self._body(s.finalbody, scope, ctl)

    def _match(self, s, scope: Scope, ctl: list[Unit]) -> None:
        u = self._unit(s, "match", scope, ctl, s.lineno, s.lineno)
        _expr_uses(s.subject, u)
        for case in s.cases:
            cu = self._unit(
                case, "case", scope, ctl + [u], case.pattern.lineno, case.pattern.lineno
            )
            for n in ast.walk(case.pattern):
                name = getattr(n, "name", None) or getattr(n, "rest", None)
                if isinstance(name, str):
                    cu.defs.add(name)
            _expr_uses(case.guard, cu)
            self._register(cu, scope)
            self._body(case.body, scope, ctl + [u, cu])

    def _simple(self, s, scope: Scope, ctl: list[Unit]) -> None:
        u = self._unit(s, type(s).__name__.lower(), scope, ctl)
        if isinstance(s, (ast.Global, ast.Nonlocal)):
            scope.globals.update(s.names)
        elif isinstance(s, ast.Assign):
            _expr_uses(s.value, u)
            for t in s.targets:
                _target_names(t, u)
        elif isinstance(s, (ast.AnnAssign, ast.AugAssign)):
            _expr_uses(s.value, u)
            _target_names(s.target, u)
            if isinstance(s, ast.AugAssign) and isinstance(s.target, ast.Name):
                u.uses.add(s.target.id)
        elif isinstance(s, (ast.Import, ast.ImportFrom)):
            self._import(s, u)
        else:
            _expr_uses(s, u)
            u.is_return = isinstance(s, ast.Return) or any(
                isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(s)
            )
            val = s.value if isinstance(s, ast.Expr) else None
            if isinstance(val, ast.Await):
                val = val.value
            if isinstance(val, ast.Call):
                _call_mutation(val, u)
        self._register(u, scope)

    def _import(self, s, u: Unit) -> None:
        if isinstance(s, ast.Import):
            for a in s.names:
                bound = a.asname or a.name.split(".")[0]
                u.defs.add(bound)
                u.imports.append(
                    (bound, a.name if a.asname else a.name.split(".")[0], None)
                )
                u.loads.append(a.name)
            return
        base = self.modname.split(".")
        if s.level:
            keep = len(base) - s.level + (1 if self.path.name == "__init__.py" else 0)
            prefix = ".".join(base[:keep])
            mod = ".".join(p for p in (prefix, s.module or "") if p)
        else:
            mod = s.module or ""
        u.loads.append(mod)
        for a in s.names:
            bound = a.asname or a.name
            u.defs.add(bound)
            u.imports.append((bound, mod, a.name))
            u.loads.append(f"{mod}.{a.name}" if mod else a.name)  # may be a submodule


# ── phase 2: the backward slice ─────────────────────────────────────────────


class Slicer:
    """Backward walk from goal writes over the executed statements."""

    def __init__(self, root: Path, trace: dict, cfg: dict):
        self.root = root
        self.trace = trace
        self.cfg = cfg
        self.files: dict[str, FileModel] = {}
        self.by_mod: dict[str, FileModel] = {}
        self.attr_index: dict[str, list[Unit]] = defaultdict(list)
        self.parse_errors: list[str] = []
        self.executed: dict[str, set[int]] = {
            _norm(f): set(v) for f, v in trace.get("lines", {}).items()
        }
        self.callees: dict[tuple[str, int], set[tuple[str, int]]] = defaultdict(set)
        # line -> module files its import ran; catches what static resolution
        # can't: sys.path-relative names, importlib, imports inside functions
        self.imported: dict[tuple[str, int], set[str]] = defaultdict(set)
        for cf, cl, tf, tl, name in trace.get("edges", []):
            if name == "<module>":
                self.imported[(_norm(cf), cl)].add(_norm(tf))
            elif not name.startswith("<"):
                self.callees[(_norm(cf), cl)].add((_norm(tf), tl))
        self.needed: set[int] = set()
        self.reasons: dict[int, str] = {}
        self.loaded: set[str] = set()  # files whose import-time code must stay
        self._uid = 0

    def _next_id(self) -> int:
        self._uid += 1
        return self._uid

    def load(self) -> None:
        """Parse every project file (the audit-test discovery rule)."""
        enc = configured_encoding(self.root)
        for p in sorted(self.root.rglob("*.py")):
            if not should_audit(p) or any(part in SKIP_PARTS for part in p.parts):
                continue
            rel = p.relative_to(self.root).as_posix()
            mod = rel[:-3].replace("/", ".")
            if mod.endswith(".__init__"):
                mod = mod[: -len(".__init__")]
            try:
                fm = FileModel(
                    p,
                    rel,
                    mod,
                    p.read_text(encoding=enc, errors="replace"),
                    self._next_id,
                )
            except (SyntaxError, ValueError) as e:
                self.parse_errors.append(f"{rel}: {e}")
                continue
            self.files[_norm(p)] = fm
            self.by_mod[mod] = fm
        for fm in self.files.values():
            for u in fm.units:
                if self.ran(u):
                    for a in u.attr_defs:
                        self.attr_index[a].append(u)
            for key, us in fm.module.defs.items():
                if key.startswith("."):
                    self.attr_index[key[1:]].extend(x for x in us if self.ran(x))

    # ── facts ───────────────────────────────────────────────────────────

    def ran(self, u: Unit) -> bool:
        """Did any line of this unit execute?"""
        lines = self.executed.get(_norm(u.file.path))
        return bool(lines) and any(ln in lines for ln in range(u.start, u.end + 1))

    def unit_at(self, file: str, line: int) -> Unit | None:
        """The innermost unit covering ``file:line``."""
        fm = self.files.get(_norm(file))
        return fm.line_unit.get(line) if fm else None

    def callee_units(self, u: Unit) -> list[Unit]:
        """Def units this unit called at runtime."""
        key = _norm(u.file.path)
        out = []
        for ln in range(u.start, u.end + 1):
            for tf, tl in self.callees.get((key, ln), ()):
                fm = self.files.get(tf)
                d = fm.funcs.get(tl) if fm else None
                if d is not None:
                    out.append(d)
        return out

    def followers(self, sink: Unit) -> list[Unit]:
        """Statements that act on what the sink opened (``fh.write(data)``)."""
        if not sink.defs:
            return []
        return [
            x
            for x in sink.scope.units
            if x is not sink and self.ran(x) and x.mutates & sink.defs
        ]

    def non_mutating(self, u: Unit) -> bool:
        """A call statement known not to change its arguments."""
        if not u.call_text:
            return False
        return any(
            fnmatch.fnmatchcase(u.call_text, pat) for pat in self.cfg["non_mutating"]
        )

    # ── the walk ────────────────────────────────────────────────────────

    def mark(self, u: Unit | None, why: str, queue: deque) -> None:
        """Queue ``u`` as needed (once)."""
        if u is None or u.id in self.needed:
            return
        self.needed.add(u.id)
        self.reasons[u.id] = why
        queue.append(u)

    def resolve(self, name: str, scope: Scope) -> list[Unit]:
        """Statements that may define ``name`` as seen from ``scope``."""
        s, first = scope, True
        while s is not None:
            if s.kind == "class" and not first:
                s = s.parent
                continue
            if name in s.globals:
                while s.parent is not None:
                    s = s.parent
            hits = s.defs.get(name)
            if hits or name in s.params:
                return list(hits or [])
            s, first = s.parent, False
        return []

    def run(self, seeds: list[tuple[Unit, str]]) -> None:
        """Propagate need from the seeds to a fixed point."""
        queue: deque = deque()
        for u, why in seeds:
            self.mark(u, why, queue)
        while queue:
            u = queue.popleft()
            self._expand(u, queue)

    def _expand(self, u: Unit, queue: deque) -> None:
        here = f"{u.file.rel}:{u.start}"
        self._load(u.file, f"module of {here}", queue)
        for mod in u.loads:
            fm = self.by_mod.get(mod)
            if fm is not None:
                self._load(fm, f"imported at {here}", queue)
        key = _norm(u.file.path)
        for ln in range(u.start, u.end + 1):
            for tf in self.imported.get((key, ln), ()):
                if tf in self.files:
                    self._load(self.files[tf], f"imported at {here}", queue)
        if u.kind == "class":
            self._import_time(
                u.file.class_scopes.get(u.id), f"class body {here}", queue
            )
        for c in u.controllers:
            self.mark(c, f"controls {here}", queue)
        sc = u.scope
        while sc is not None and sc.def_unit is not None:
            self.mark(sc.def_unit, f"encloses {here}", queue)
            sc = sc.parent
        for name in u.uses:
            for d in self.resolve(name, u.scope):
                if d is u or not self.ran(d):
                    continue
                if name in d.mutates and name not in d.defs and self.non_mutating(d):
                    continue
                if (
                    name in d.mutates
                    and name not in d.defs
                    and self._pure_project_call(d)
                ):
                    continue
                self.mark(d, f"defines {name!r} for {here}", queue)
        for root, attr in u.attr_uses:
            for d in self._attr_defs(u, root, attr):
                self.mark(d, f"defines .{attr} for {here}", queue)
        for bound, mod, orig in u.imports:
            self._chase_import(mod, orig, here, queue)
        for d in self.callee_units(u):
            self._seed_callee(d, here, queue)
        if u.kind in ("for", "while"):  # early exits shape what the loop does
            for x in u.scope.units:
                if (
                    u in x.controllers
                    and x.kind in ("break", "continue")
                    and self.ran(x)
                ):
                    self.mark(x, f"exits loop {here}", queue)

    def _load(self, fm: FileModel, why: str, queue: deque) -> None:
        """A kept module runs its top level at import, so that code stays —
        and so does every package ``__init__`` above it."""
        key = _norm(fm.path)
        if key in self.loaded:
            return
        self.loaded.add(key)
        self._import_time(fm.module, why, queue)
        parts = fm.modname.split(".")
        for i in range(len(parts) - 1, 0, -1):
            pkg = self.by_mod.get(".".join(parts[:i]))
            if pkg is not None:
                self._load(pkg, f"package of {fm.rel}", queue)

    def _import_time(self, scope: Scope | None, why: str, queue: deque) -> None:
        """Executed statements of a module/class body, except defs and
        classes (those stay only when a kept statement loads their name)."""
        for x in scope.units if scope is not None else ():
            if x.kind not in ("def", "class") and self.ran(x):
                self.mark(x, f"runs at import ({why})", queue)

    def _attr_defs(self, u: Unit, root: str, attr: str) -> list[Unit]:
        for d in self.resolve(root, u.scope) if root else []:
            for bound, mod, orig in d.imports:
                if bound == root and orig is None and mod in self.by_mod:
                    target = self.by_mod[mod]
                    return [x for x in target.module.defs.get(attr, []) if self.ran(x)]
        return self.attr_index.get(attr, [])

    def _chase_import(
        self, mod: str, orig: str | None, here: str, queue: deque
    ) -> None:
        if orig is None:
            return
        fm = self.by_mod.get(mod)
        if fm is None:
            return
        for d in fm.module.defs.get(orig, []):
            if self.ran(d):
                self.mark(d, f"imported for {here}", queue)

    def _seed_callee(self, d: Unit, here: str, queue: deque) -> None:
        self.mark(d, f"called from {here}", queue)
        scope = d.file.func_scopes.get(d.id)
        if scope is None:
            return
        for x in self._all_units(d.file, scope):
            if not self.ran(x):
                continue
            if x.is_return:
                self.mark(x, f"returns from {d.file.rel}:{d.start}", queue)
            elif self._side_effect(x, scope):
                self.mark(x, f"side effect of {d.file.rel}:{d.start}", queue)

    def _all_units(self, fm: FileModel, scope: Scope) -> list[Unit]:
        return [x for x in fm.units if x.scope is scope]

    def _side_effect(self, x: Unit, scope: Scope) -> bool:
        if x.mutates & scope.params and not self.non_mutating(x):
            return True
        if x.attr_defs and x.kind in ("assign", "annassign", "augassign"):
            return True
        return bool(x.defs & scope.globals)

    def _pure_project_call(self, d: Unit) -> bool:
        """An expression-statement call whose project callees mutate nothing."""
        callees = self.callee_units(d)
        if not callees or not d.call_text:
            return False
        for c in callees:
            scope = c.file.func_scopes.get(c.id)
            if scope is None:
                return False
            if any(self._side_effect(x, scope) for x in self._all_units(c.file, scope)):
                return False
        return True


# ── goals, report ───────────────────────────────────────────────────────────


def match_goal(path: str, root: Path, patterns: list[str]) -> bool:
    """Does a written file match one of the --goal globs?"""
    p = Path(path)
    try:
        rel = p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel = None
    for pat in patterns:
        pat = pat.replace("\\", "/")
        if fnmatch.fnmatch(p.as_posix(), pat) or (rel and fnmatch.fnmatch(rel, pat)):
            return True
        if rel and fnmatch.fnmatch(rel, pat.rstrip("/") + "/*"):
            return True
    return False


def goal_seeds(sl: Slicer, goals: list[str]) -> tuple[list, list[dict]]:
    """Units on the call stack of every goal write."""
    seeds, hits = [], []
    for ev in sl.trace.get("io", []):
        if ev["op"] != "write" or not match_goal(ev["path"], sl.root, goals):
            continue
        hits.append(ev)
        name = Path(ev["path"]).name
        for i, (f, ln) in enumerate(ev["stack"]):
            u = sl.unit_at(f, ln)
            why = "writes goal" if i == 0 else "on the call stack of a goal write"
            seeds.append((u, f"{why} {name}"))
            if i == 0 and u is not None:
                seeds.extend((x, f"fills goal {name}") for x in sl.followers(u))
    return [(u, w) for u, w in seeds if u is not None], hits


def _ranges(lines: list[int]) -> str:
    out, lines = [], sorted(set(lines))
    i = 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and lines[j + 1] == lines[j] + 1:
            j += 1
        out.append(str(lines[i]) if i == j else f"{lines[i]}-{lines[j]}")
        i = j + 1
    return ",".join(out)


def _func_rows(sl: Slicer, fm: FileModel) -> list[dict]:
    rows = []
    for d in {u.id: u for u in fm.funcs.values()}.values():
        scope = fm.func_scopes[d.id]
        body = [x for x in fm.units if _inside(x.scope, scope)]
        ran = [x for x in body if sl.ran(x)]
        if d.id in sl.needed:
            cut = [
                ln
                for x in ran
                if x.id not in sl.needed
                for ln in range(x.start, x.end + 1)
            ]
            status = "partial" if cut else "needed"
        else:
            cut, status = [], "ran-unused" if ran else "never-ran"
        rows.append(
            {
                "name": _qualname(scope),
                "line": d.start,
                "end": d.node.end_lineno,
                "status": status,
                "ran_units": len(ran),
                "needed_units": sum(1 for x in ran if x.id in sl.needed),
                "cut_lines": _ranges(cut),
            }
        )
    return sorted(rows, key=lambda r: r["line"])


def _inside(scope: Scope | None, outer: Scope) -> bool:
    while scope is not None:
        if scope is outer:
            return True
        scope = scope.parent
    return False


def _qualname(scope: Scope) -> str:
    parts = []
    while scope is not None and scope.kind != "module":
        parts.append(scope.name)
        scope = scope.parent
    return ".".join(reversed(parts))


def _io_rows(sl: Slicer, goals: list[str]) -> dict:
    written = {_norm(e["path"]) for e in sl.trace.get("io", []) if e["op"] == "write"}
    inputs, side, goal_files = {}, {}, {}
    for ev in sl.trace.get("io", []):
        u = sl.unit_at(*ev["stack"][0])
        where = f"{u.file.rel}:{ev['stack'][0][1]}" if u else "?"
        try:
            shown = Path(ev["path"]).resolve().relative_to(sl.root.resolve()).as_posix()
        except ValueError:
            shown = ev["path"]
        if ev["op"] == "write":
            bucket = goal_files if match_goal(ev["path"], sl.root, goals) else side
            bucket.setdefault(shown, where)
        elif u is not None and u.id in sl.needed:
            made_here = _norm(ev["path"]) in written
            inputs.setdefault(shown, {"read_at": where, "made_by_this_run": made_here})
    return {"goals": goal_files, "side_outputs": side, "inputs": inputs}


def build_report(sl: Slicer, goals: list[str], hits: list[dict]) -> dict:
    """Everything the text and JSON views show."""
    files = []
    for fm in sl.files.values():
        ran = [u for u in fm.units if sl.ran(u)]
        need = [u for u in ran if u.id in sl.needed]
        loaded = _norm(fm.path) in sl.loaded  # kept code imports it
        status = "keep" if need or loaded else ("ran-unused" if ran else "never-ran")
        if not fm.units and fm.path.name == "__init__.py":
            status = "package"
        files.append(
            {
                "file": fm.rel,
                "status": status,
                "lines": sum(u.end - u.start + 1 for u in fm.units),
                "ran_lines": sum(u.end - u.start + 1 for u in ran),
                "needed_lines": sum(u.end - u.start + 1 for u in need),
                "ran_units": len(ran),
                "needed_units": len(need),
                "functions": _func_rows(sl, fm) if status == "keep" else [],
            }
        )
    for f in files:  # an empty __init__.py stays when its package keeps code
        if f["status"] == "package":
            pkg = f["file"].rsplit("/", 1)[0] + "/" if "/" in f["file"] else ""
            used = any(
                g["status"] == "keep" and g["file"].startswith(pkg) for g in files
            )
            f["status"] = "keep" if used else "never-ran"
    order = {"keep": 0, "ran-unused": 1, "never-ran": 2}
    files.sort(key=lambda f: (order[f["status"]], f["file"]))
    return {
        "goals": goals,
        "goal_writes": len(hits),
        "files": files,
        "io": _io_rows(sl, goals),
        "parse_errors": sl.parse_errors,
        "why": {
            f"{u.file.rel}:{u.start}": sl.reasons[u.id]
            for fm in sl.files.values()
            for u in fm.units
            if u.id in sl.needed
        },
    }


def format_report(rep: dict, show_lines: bool) -> str:
    """Human view of build_report()."""
    out = []
    by = defaultdict(list)
    for f in rep["files"]:
        by[f["status"]].append(f)
    tot = {
        k: sum(f[k] for f in rep["files"])
        for k in ("lines", "ran_lines", "needed_lines")
    }
    out.append(
        f"prune: goals {', '.join(rep['goals']) or '(none)'} — {rep['goal_writes']} goal write(s)"
    )
    out.append(
        f"files: {len(by['keep'])} keep · {len(by['ran-unused'])} ran but unused · "
        f"{len(by['never-ran'])} never ran"
    )
    out.append(
        f"statement lines: {tot['lines']} in project · {tot['ran_lines']} ran · "
        f"{tot['needed_lines']} needed for the goals"
    )
    out.append("")
    out.append("KEEP")
    for f in by["keep"]:
        out.append(
            f"  {f['file']}  ({f['needed_units']}/{f['ran_units']} executed statements needed)"
        )
        for fn in f["functions"]:
            if fn["status"] == "needed":
                continue
            tag = {"partial": "trim", "ran-unused": "cut (ran)", "never-ran": "cut"}[
                fn["status"]
            ]
            extra = (
                f"  lines {fn['cut_lines']}" if show_lines and fn["cut_lines"] else ""
            )
            out.append(f"      {tag:<10} {fn['name']}  :{fn['line']}{extra}")
    for status, title in (
        ("ran-unused", "CUT — ran, fed nothing you asked for"),
        ("never-ran", "CUT — never ran"),
    ):
        if by[status]:
            out.append("")
            out.append(title)
            out.extend(f"  {f['file']}" for f in by[status])
    io = rep["io"]
    out.append("")
    out.append("DATA")
    for p, d in io["inputs"].items():
        src = (
            "made earlier in this run"
            if d["made_by_this_run"]
            else "ship it or make it with another run"
        )
        out.append(f"  input   {p}  (read at {d['read_at']}; {src})")
    for p, w in io["goals"].items():
        out.append(f"  goal    {p}  (written at {w})")
    for p, w in io["side_outputs"].items():
        out.append(f"  side    {p}  (written at {w})")
    for e in rep["parse_errors"]:
        out.append(f"  skipped (does not parse): {e}")
    return "\n".join(out)


# ── CLI ─────────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    """Flags for `audit-test prune`."""
    p = argparse.ArgumentParser(
        prog="audit-test prune",
        description="Which code does this command need to produce these outputs?",
        epilog='example: audit-test prune -p work15 --goal "out/sheets/*.png" -- python main.py render --strokes',
    )
    p.add_argument(
        "--path", "-p", default=".", help="project root (also the run's cwd)"
    )
    p.add_argument(
        "--goal",
        "-g",
        action="append",
        default=[],
        help="glob of output files you want (repeatable)",
    )
    p.add_argument(
        "--lines",
        action="store_true",
        help="list the cuttable line ranges inside kept functions",
    )
    p.add_argument("--json", metavar="FILE", help="write the full report as JSON")
    p.add_argument(
        "--save-trace", metavar="FILE", help="keep the recording to re-slice later"
    )
    p.add_argument(
        "--trace", metavar="FILE", help="re-slice a saved recording instead of running"
    )
    p.add_argument("cmd", nargs=argparse.REMAINDER, help="-- the command to run")
    return p


def main(argv: list[str] | None = None) -> int:
    """`audit-test prune ...` — returns a process exit code."""
    force_utf8_streams()
    a = build_parser().parse_args(argv)
    root = Path(a.path).resolve()
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if len(cmd) == 1 and " " in cmd[0]:
        cmd = shlex.split(cmd[0], posix=os.name != "nt")
    if not root.is_dir():
        print(f"prune: not a directory: {root}", file=sys.stderr)
        return 2
    cfg = load_config(root)
    if a.trace:
        try:
            trace = json.loads(Path(a.trace).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"prune: cannot read trace {a.trace}: {e}", file=sys.stderr)
            return 2
    elif cmd:
        trace, code = record(cmd, root, cfg)
        if code:
            print(
                f"prune: the command exited with {code}; slicing what was recorded",
                file=sys.stderr,
            )
    else:
        print("prune: give the command after --, or --trace FILE", file=sys.stderr)
        return 2
    if a.save_trace:
        Path(a.save_trace).write_text(json.dumps(trace), encoding="utf-8")
    sl = Slicer(root, trace, cfg)
    sl.load()
    seeds, hits = goal_seeds(sl, a.goal)
    if not hits:
        _print_written(sl, a.goal)
    sl.run(seeds)
    rep = build_report(sl, a.goal, hits)
    print(format_report(rep, a.lines))
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=2), encoding="utf-8")
    return 0 if hits else 1


def _print_written(sl: Slicer, goals: list[str]) -> None:
    written = sorted({e["path"] for e in sl.trace.get("io", []) if e["op"] == "write"})
    what = f"no written file matches {goals}" if goals else "no --goal given"
    print(f"prune: {what}. Files this run wrote:", file=sys.stderr)
    for w in written[:50]:
        print(f"  {w}", file=sys.stderr)
    if len(written) > 50:
        print(f"  ... {len(written) - 50} more", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
