"""OCaml side of ``callgraph`` — fills the same CallGraph from tree-sitter.

Nodes: one module per ``.ml`` (``foo_bar.ml`` → ``Foo_bar``), its nested
``module M = struct … end`` modules, and every function-shaped ``let`` —
top-level, in nested modules, and local helpers (``Foo.f.helper``). Edges:

  calls       an application ``f x`` / ``M.f x`` / ``Lib.M.f x``
  references  a function passed as a value (``List.iter f xs``)

Names resolve lexically — local helpers and parameters, then the enclosing
modules, then their ``open``s, then other files' modules (a leading dune
library wrapper ``Lib.`` is dropped when that is the only way to resolve).
Everything else (Stdlib, opam libraries) counts as external. All edges are
L1: OCaml has no dynamic dispatch to guess at, objects aside.
"""

import tree_sitter as ts
import tree_sitter_ocaml as tsocaml

from audit_code.adapters.ocaml.phd import _is_function_binding
from audit_code.core.audit_shared import configured_encoding

_PARSER = ts.Parser(ts.Language(tsocaml.language_ocaml()))


def _t(node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def module_name(stem: str) -> str:
    return stem[:1].upper() + stem[1:]


class _MScope:
    """One module level: its functions, submodules and opens."""

    __slots__ = ("id", "funcs", "mods", "parent", "opens", "aliases", "includes")

    def __init__(self, mid: str, parent: "_MScope | None"):
        self.id, self.parent = mid, parent
        self.funcs: dict[str, str] = {}
        self.mods: dict[str, _MScope] = {}
        self.opens: list[str] = []
        self.aliases: dict[str, str] = {}  # let f = M.g
        self.includes: list[str] = []


class _Frame:
    """One function body or local-open region: local helpers, names that
    shadow (params), and modules opened locally (`M.( … )`, `let open M in`)."""

    __slots__ = ("funcs", "shadow", "opens")

    def __init__(self, shadow: set[str], opens: list[str] | None = None):
        self.funcs: dict[str, str] = {}
        self.shadow = shadow
        self.opens = opens or []


def _binding_name(b, src) -> str | None:
    pat = b.child_by_field_name("pattern")
    return _t(pat, src) if pat is not None and pat.type == "value_name" else None


def _params(b, src) -> set[str]:
    names: set[str] = set()
    for c in b.children:
        if c.type == "parameter":
            stack = [c]
            while stack:
                n = stack.pop()
                if n.type == "value_pattern":
                    names.add(_t(n, src))
                stack.extend(n.children)
    return names


class _Loader:
    def __init__(self, g, node_cls, mod_cls):
        self.g, self.Node, self.Mod = g, node_cls, mod_cls
        self.tops: dict[str, _MScope] = {}
        self.jobs: list[tuple[str, object, _MScope, bytes]] = []
        # `module T = Some_file` / `module E = A.B.Env`: (scope, name, path)
        self.mod_aliases: list[tuple[_MScope, str, str]] = []

    # ── pass 1: modules + top-level functions of every file ──

    def index_files(self, files) -> None:
        enc = configured_encoding(self.g.root)
        for path in sorted(files):
            rel = path.relative_to(self.g.root).as_posix()
            try:
                text = path.read_text(encoding=enc, errors="replace")
            except OSError as e:
                self.g.skipped.append((rel, f"unreadable: {e}"))
                continue
            src = text.encode("utf-8")
            root = _PARSER.parse(src).root_node
            name = module_name(path.stem)
            if name in self.tops or name in self.g.nodes:  # same stem twice
                name = ".".join(path.relative_to(self.g.root).with_suffix("").parts)
            mod = self.Mod(name, rel, False, text, None)
            self.g.mods[name] = mod
            self.g.nodes[name] = self.Node(
                name, "module", name.rsplit(".", 1)[-1], mod, 1, text.count("\n") + 1
            )
            scope = self.tops[name] = _MScope(name, None)
            self._index_struct(root, scope, mod, src)
        self._bind_module_aliases()
        for owner, node, scope, src in self.jobs:
            self.g._guarded(
                self.g.nodes[owner].mod.rel,
                owner,
                self._walk_job,
                owner,
                node,
                scope,
                src,
            )

    def _add(self, nid, kind, name, mod, node) -> str:
        if nid in self.g.nodes:  # shadowing redefinition: keep one node, widen
            n = self.g.nodes[nid]
            n.line = min(n.line, node.start_point[0] + 1)
            n.end = max(n.end, node.end_point[0] + 1)
            return nid
        self.g.nodes[nid] = self.Node(
            nid, kind, name, mod, node.start_point[0] + 1, node.end_point[0] + 1
        )
        return nid

    def _index_struct(self, container, ms: _MScope, mod, src) -> None:
        for child in container.named_children:
            if child.type == "value_definition":
                for b in child.named_children:
                    if b.type != "let_binding":
                        continue
                    name = _binding_name(b, src)
                    if name and _is_function_binding(b):
                        nid = self._add(f"{ms.id}.{name}", "function", name, mod, b)
                        ms.funcs[name] = nid
                        self.jobs.append((nid, b, ms, src))
                    else:  # `let () = main ()`, `let x = f y`: owned by the module
                        body = b.child_by_field_name("body")
                        if name and body is not None and body.type == "value_path":
                            ms.aliases[name] = _t(body, src).replace(" ", "")
                        self.jobs.append((ms.id, b, ms, src))
            elif child.type == "module_definition":
                for mb in child.named_children:
                    if mb.type != "module_binding":
                        continue
                    mname = next(
                        (c for c in mb.named_children if c.type == "module_name"), None
                    )
                    body = next(
                        (c for c in mb.named_children if c.type == "structure"), None
                    )
                    if mname is not None and body is None:
                        target = mb.child_by_field_name("body")
                        if target is not None and target.type == "module_path":
                            alias = _t(target, src).replace(" ", "")
                            self.mod_aliases.append((ms, _t(mname, src), alias))
                    if mname is None or body is None:
                        continue
                    sub = _MScope(f"{ms.id}.{_t(mname, src)}", ms)
                    ms.mods[_t(mname, src)] = sub
                    self._add(sub.id, "module", _t(mname, src), mod, mb)
                    self._index_struct(body, sub, mod, src)
            elif child.type == "open_module":
                path = next(
                    (c for c in child.named_children if "module" in c.type), None
                )
                if path is not None:
                    ms.opens.append(_t(path, src).replace(" ", ""))
            elif child.type == "include_module":
                path = child.child_by_field_name("module")
                if path is not None:
                    ms.includes.append(_t(path, src).replace(" ", ""))
            elif child.type == "expression_item":
                self.jobs.append((ms.id, child, ms, src))

    def _bind_module_aliases(self) -> None:
        """Point each alias at its module; rounds settle aliases of aliases."""
        pending = list(self.mod_aliases)
        for _round in range(8):
            left = []
            for ms, name, path in pending:
                target = self._module(path, ms)
                if target is None:
                    left.append((ms, name, path))
                elif target is not ms:
                    ms.mods.setdefault(name, target)
            if len(left) == len(pending):
                break
            pending = left

    # ── resolution ──

    def _module(self, path: str, ms: _MScope | None) -> _MScope | None:
        first, *rest = path.split(".")
        found = None
        m = ms
        while m is not None and found is None:
            found = m.mods.get(first)
            for o in m.opens if found is None else ():
                om = self._module_abs(o)
                found = om.mods.get(first) if om else None
                if found:
                    break
            m = m.parent
        if found is None:
            found = self.tops.get(first)
        for part in rest:
            found = found.mods.get(part) if found else None
        return found

    def _module_abs(self, path: str) -> _MScope | None:
        first, *rest = path.split(".")
        found = self.tops.get(first)
        for part in rest:
            found = found.mods.get(part) if found else None
        return found

    def _member(self, m: _MScope, name: str, depth: int = 0) -> str | None:
        """*name* defined in module *m*: a function, an alias, or included."""
        if depth > 8:  # alias / include cycles
            return None
        if name in m.funcs:
            return m.funcs[name]
        if name in m.aliases:
            return self._resolve(m.aliases[name], [], m, depth + 1)
        for inc in m.includes:
            im = self._module(inc, m.parent or m)
            hit = self._member(im, name, depth + 1) if im is not None else None
            if hit:
                return hit
        return None

    def _resolve(
        self, text: str, frames: list[_Frame], ms: _MScope, depth: int = 0
    ) -> str | None:
        parts = [p.strip() for p in text.split(".")]
        name = parts[-1]
        if len(parts) == 1:
            for fr in reversed(frames):
                if name in fr.funcs:
                    return fr.funcs[name]
                for o in fr.opens:
                    om = self._module(o, ms)
                    hit = self._member(om, name, depth) if om is not None else None
                    if hit:
                        return hit
                if name in fr.shadow:
                    return None
            m: _MScope | None = ms
            while m is not None:
                hit = self._member(m, name, depth)
                if hit:
                    return hit
                for o in m.opens:
                    om = self._module(o, m)
                    hit = self._member(om, name, depth) if om is not None else None
                    if hit:
                        return hit
                m = m.parent
            return None
        mpath = ".".join(parts[:-1])
        target = self._module(mpath, ms)
        if target is None and len(parts) > 2:  # dune-wrapped `Lib.Mod.f`
            target = self._module(".".join(parts[1:-1]), ms)
        return self._member(target, name, depth) if target else None

    # ── pass 2: edges ──

    def _walk_job(self, owner, node, ms, src) -> None:
        if owner != ms.id:  # a function: its params shadow, its body is walked
            frames = [_Frame(_params(node, src))]
            body = node.child_by_field_name("body")
            self._walk(owner, body if body is not None else node, ms, frames, src)
        else:
            self._walk(owner, node, ms, [], src)

    def _walk(self, owner, node, ms, frames, src) -> None:
        stack = [(node, owner, frames)]
        while stack:
            n, own, frs = stack.pop()
            t = n.type
            if t == "let_binding" and _is_function_binding(n):
                name = _binding_name(n, src)
                if name:  # local helper: a node of its own, visible to siblings
                    nid = self._add(
                        f"{own}.{name}",
                        "function",
                        name,
                        self.g.nodes[own].mod,
                        n,
                    )
                    if frs:
                        frs[-1].funcs[name] = nid
                    body = n.child_by_field_name("body")
                    inner = frs + [_Frame(_params(n, src))]
                    if body is not None:
                        stack.append((body, nid, inner))
                    continue
            if t == "fun_expression":
                frs = frs + [_Frame(_params(n, src))]
            elif t == "local_open_expression":  # M.( … )
                mp = next((c for c in n.children if c.type == "module_path"), None)
                if mp is not None:
                    frs = frs + [_Frame(set(), [_t(mp, src).replace(" ", "")])]
            elif t == "let_expression":  # let open M in …
                op = next((c for c in n.children if c.type == "open_module"), None)
                mp = op.child_by_field_name("module") if op is not None else None
                if mp is not None:
                    frs = frs + [_Frame(set(), [_t(mp, src).replace(" ", "")])]
            if t == "application_expression":
                fn = n.child_by_field_name("function")
                if fn is not None and fn.type == "value_path":
                    self._link(own, fn, frs, ms, src, "calls")
                for c in reversed(n.children):
                    if c != fn:
                        stack.append((c, own, frs))
                continue
            if t == "value_path":
                self._link(own, n, frs, ms, src, "references")
                continue
            # source order (stack is LIFO): a helper is bound before its use
            for c in reversed(n.children):
                stack.append((c, own, frs))

    def _link(self, own, path_node, frames, ms, src, etype) -> None:
        text = _t(path_node, src).replace(" ", "")
        target = self._resolve(text, frames, ms)
        line = path_node.start_point[0] + 1
        stats = self.g.stats
        if etype == "calls":
            stats["calls"] += 1
        if target is None:
            if etype == "calls":
                stats["external" if "." in text else "unknown_name"] += 1
            return
        if etype == "calls":
            stats["resolved"] += 1
        if target != own or etype == "calls":
            self.g._edge(own, target, etype, line, 1)


def load_ocaml(g, files, node_cls, mod_cls) -> None:
    """Add every OCaml ``.ml`` in *files* to CallGraph *g*."""
    _Loader(g, node_cls, mod_cls).index_files([f for f in files if f.suffix == ".ml"])
