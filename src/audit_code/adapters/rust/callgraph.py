"""Rust side of ``callgraph`` — fills the same CallGraph from tree-sitter.

Nodes: a module per file (``src/engine/core.rs`` → ``engine.core``) and per
inline ``mod``, each struct / enum / trait, every function and method, and
functions nested in functions. Edges:

  calls         ``f(x)``, ``a::f(x)``, ``T::new()``, ``value.method()``
  instantiates  ``T { .. }`` and tuple constructors ``T(..)``
  references    a function passed by name (``map(parse)``)

Paths follow `use` lines, globs, re-exports and the crate layout. A method
call resolves when the receiver's type is written down somewhere: `self`,
parameters, typed or constructed `let`s, struct fields, return types, seen
through references and wrappers like ``Box`` or ``Option``. A call on a trait
goes to the trait's method and, at level 2, to each implementation. Calls
inside macros (``assert_eq!(f(1), 2)``) are read from the macro's tokens.
Closures' parameters and generic receivers stay unknown.
"""

from pathlib import Path

from audit_code.adapters.rust.crates import CrateIndex, ModPath, ModuleFile
from audit_code.adapters.rust.phd import PARSER, function_name, path_segments
from audit_code.adapters.rust.uses import expand_use
from audit_code.core.audit_shared import configured_encoding
from audit_code.engines.polyglot.treepack import node_line, node_text, read_source

_MAX_HOPS = 12  # `pub use` chains; also stops cycles
# Types whose methods mostly forward to what they hold.
_WRAPPERS = frozenset(
    {"Box", "Rc", "Arc", "Option", "Result", "RefCell", "Cell", "Mutex", "RwLock",
     "Ref", "RefMut", "MutexGuard", "Pin", "Cow", "ManuallyDrop"}
)  # fmt: skip
# Methods that hand back the receiver, or what a wrapper around it holds.
_SAME_TYPE = frozenset(
    {"unwrap", "expect", "clone", "as_ref", "as_mut", "borrow", "borrow_mut", "lock",
     "read", "write", "unwrap_or_default", "to_owned", "take", "iter", "as_deref"}
)  # fmt: skip


class _Type:
    __slots__ = (
        "id",
        "name",
        "mod",
        "is_trait",
        "methods",
        "fields",
        "traits",
        "impls",
    )

    def __init__(self, tid: str, name: str, mod: "_Module", is_trait: bool):
        self.id, self.name, self.mod, self.is_trait = tid, name, mod, is_trait
        self.methods: dict[str, str] = {}
        self.fields: dict[str, object] = {}  # field -> type node
        self.traits: list[_Type] = []
        self.impls: list[_Type] = []


class _Module:
    __slots__ = (
        "id",
        "info",
        "inline",
        "funcs",
        "types",
        "uses",
        "globs",
        "src",
        "gmod",
    )

    def __init__(self, mid: str, info: ModuleFile, inline: ModPath, src: bytes, gmod):
        self.id, self.info, self.inline = mid, info, inline
        self.src, self.gmod = src, gmod
        self.funcs: dict[str, str] = {}
        self.types: dict[str, _Type] = {}
        self.uses: dict[str, tuple[str, ...]] = {}
        self.globs: list[tuple[str, ...]] = []


class _Job:
    """A body to walk: who owns the calls, and what `self` is."""

    __slots__ = ("owner", "node", "mod", "self_type", "env", "local")

    def __init__(self, owner, node, mod, self_type=None):
        self.owner, self.node, self.mod, self.self_type = owner, node, mod, self_type
        # variable -> its type; a parameter holds its node until first asked
        self.env: dict[str, object] = {}
        self.local: dict[str, str] = {}  # functions nested in this one


class _Loader:
    def __init__(self, g, node_cls, mod_cls):
        self.g, self.Node, self.Mod = g, node_cls, mod_cls
        self.index = CrateIndex(g.root)
        self.modules: dict[tuple[Path, ModPath], _Module] = {}
        self.returns: dict[str, tuple[object, _Module, _Type | None]] = {}
        self.jobs: list[_Job] = []
        self.impl_blocks: list[tuple[object, _Module]] = []
        self._trait_ids: dict[str, _Type] | None = None
        self._names: dict[tuple[str, str], object] = {}

    # ── pass 1: modules, types and functions of every file ──

    def add_files(self, files: list[Path]) -> None:
        encoding = configured_encoding(self.g.root)
        for path in sorted(files):
            path = path.resolve()
            rel = path.relative_to(self.g.root).as_posix()
            src = read_source(path, encoding)
            info = self.index.files.get(path)
            if src is None or info is None:
                self.g.skipped.append((rel, "unreadable"))
                continue
            text = src.decode("utf-8")
            name = self._module_id(info, rel)
            gmod = self.Mod(name, rel, False, text, None)
            self.g.mods[name] = gmod
            self.g.nodes[name] = self.Node(
                name, "module", name.rsplit(".", 1)[-1], gmod, 1, text.count("\n") + 1
            )
            mod = self.modules[(path, ())] = _Module(name, info, (), src, gmod)
            self._index(PARSER.parse(src).root_node, mod)
        for block, mod in self.impl_blocks:
            self._index_impl(block, mod)
        for job in self.jobs:  # grows while nested functions are found
            self.g._guarded(job.mod.gmod.rel, job.owner, self._walk, job)

    def _module_id(self, info: ModuleFile, rel: str) -> str:
        parts = (info.base[1:] if info.base[:1] == ("src",) else info.base) + (
            (info.path.stem,) if info.is_root else info.mod_path
        )
        if len(self.index.names) > 1:
            crate = next(
                (n for n, d in self.index.names.items() if d == info.crate), None
            )
            parts = ((crate,) if crate else ()) + parts
        name = ".".join(parts)
        if not name or name in self.g.nodes or name in self.g.mods:
            name = rel.removesuffix(info.path.suffix).replace("/", ".")
        return rel if name in self.g.nodes else name

    def _add(self, parent: str, kind: str, name: str, mod: _Module, node) -> str:
        nid = f"{parent}.{name}"
        if nid in self.g.nodes:  # the other half of a #[cfg] pair, or a trait impl
            nid = f"{nid}@{node_line(node)}"
        self.g.nodes[nid] = self.Node(
            nid, kind, name, mod.gmod, node_line(node), node.end_point[0] + 1
        )
        return nid

    def _index(self, container, mod: _Module) -> None:
        for item in container.named_children:
            kind = item.type
            name = function_name(item, mod.src)
            if kind == "function_item":
                mod.funcs[name] = self._function(mod.id, "function", item, mod, None)
            elif kind in ("struct_item", "enum_item", "trait_item", "union_item"):
                tid = self._add(mod.id, "class", name, mod, item)
                found = _Type(tid, name, mod, kind == "trait_item")
                mod.types[name] = found
                self._index_type(item, found)
            elif kind == "impl_item":
                self.impl_blocks.append((item, mod))
            elif kind == "mod_item" and (body := item.child_by_field_name("body")):
                inline = mod.inline + (name,)
                sid = self._add(mod.id, "module", name, mod, item)
                sub = _Module(sid, mod.info, inline, mod.src, mod.gmod)
                self.modules[(mod.info.path, inline)] = sub
                self._index(body, sub)
            elif kind == "use_declaration":
                self._index_use(item, mod)
            elif kind in ("const_item", "static_item", "macro_invocation"):
                self.jobs.append(_Job(mod.id, item, mod))

    def _index_use(self, item, mod: _Module) -> None:
        self._names.clear()
        arg = item.child_by_field_name("argument")
        for segs, name in expand_use(node_text(arg, mod.src)) if arg else ():
            if name == "*":
                mod.globs.append(segs[:-1])
            else:
                mod.uses[name] = segs

    def _function(self, parent, kind, item, mod: _Module, self_type) -> str:
        nid = self._add(parent, kind, function_name(item, mod.src), mod, item)
        returned = item.child_by_field_name("return_type")
        if returned is not None:
            self.returns[nid] = (returned, mod, self_type)
        job = _Job(nid, item.child_by_field_name("body"), mod, self_type)
        params = item.child_by_field_name("parameters")
        for param in params.named_children if params is not None else ():
            pattern = param.child_by_field_name("pattern")
            if pattern is not None and pattern.type == "identifier":
                job.env[node_text(pattern, mod.src)] = param
        self.jobs.append(job)
        return nid

    def _index_type(self, item, owner: _Type) -> None:
        body = item.child_by_field_name("body")
        for member in body.named_children if body is not None else ():
            if member.type == "field_declaration":
                name = member.child_by_field_name("name")
                owner.fields[node_text(name, owner.mod.src)] = (
                    member.child_by_field_name("type")
                )
            elif member.type == "function_item":  # a trait's default method
                self._method(member, owner, owner.mod)
            elif member.type == "function_signature_item":
                name = function_name(member, owner.mod.src)
                owner.methods[name] = self._add(
                    owner.id, "method", name, owner.mod, member
                )

    def _method(self, item, owner: _Type, mod: _Module) -> None:
        name = function_name(item, mod.src)
        nid = self._function(owner.id, "method", item, mod, owner)
        owner.methods.setdefault(name, nid)

    def _index_impl(self, block, mod: _Module) -> None:
        owner = self._named_type(block.child_by_field_name("type"), mod, None)
        trait_node = block.child_by_field_name("trait")
        trait = self._named_type(trait_node, mod, None) if trait_node else None
        if owner is not None and trait is not None:
            owner.traits.append(trait)
            trait.impls.append(owner)
        body = block.child_by_field_name("body")
        for member in body.named_children if body is not None else ():
            if member.type != "function_item":
                continue
            if owner is not None:
                self._method(member, owner, mod)
            else:  # `impl Trait for u8`: keep the function, under the module
                self._function(mod.id, "method", member, mod, None)

    # ── paths ──

    def _root(self, mod: _Module) -> _Module | None:
        info = self.index.root_of(mod.info)
        return self.modules.get((info.path, ())) if info is not None else None

    def _parent(self, mod: _Module) -> _Module | None:
        if mod.inline:
            return self.modules.get((mod.info.path, mod.inline[:-1]))
        if not mod.info.mod_path:
            return None
        info = self.index.module(mod.info, mod.info.mod_path[:-1])
        return self.modules.get((info.path, ())) if info is not None else None

    def _crate(self, name: str) -> _Module | None:
        crate = self.index.names.get(name)
        for (path, inline), mod in self.modules.items():
            if not inline and mod.info.crate == crate and path.stem == "lib":
                if mod.info.is_root:
                    return mod
        return None

    def _in_module(self, mod: _Module, name: str, hops: int):
        """What *name* means inside *mod*, imports included.

        Remembered per name: modules that glob-import each other
        (``use super::*``) would otherwise be searched over and over. The
        entry is None while a search is under way, which ends cycles.
        """
        key = (mod.id, name)
        if key not in self._names:
            self._names[key] = None
            self._names[key] = self._search(mod, name, hops)
            if hops == 0:
                # What a cycle cut short may be wrong for a fresh search.
                self._names = {k: v for k, v in self._names.items() if v is not None}
                self._names.setdefault(key, None)
        return self._names[key]

    def _search(self, mod: _Module, name: str, hops: int):
        found = (
            mod.funcs.get(name)
            or mod.types.get(name)
            or self.modules.get((mod.info.path, mod.inline + (name,)))
        )
        if found is not None or hops > _MAX_HOPS:
            return found
        child = self.index.module(mod.info, mod.info.mod_path + mod.inline + (name,))
        if child is not None and child.path != mod.info.path:
            return self.modules.get((child.path, ()))
        segs = mod.uses.get(name)
        if segs is not None and segs != (name,):
            return self._resolve(mod, segs, hops + 1, skip_use=name)
        for glob in mod.globs:
            target = self._resolve(mod, glob, hops + 1)
            if isinstance(target, _Module) and target is not mod:
                found = self._in_module(target, name, hops + 1)
                if found is not None:
                    return found
        return None

    def _resolve(self, mod: _Module, segs, hops: int = 0, skip_use: str = ""):
        """The function id, type or module a path names; None when external."""
        if not segs or hops > _MAX_HOPS:
            return None
        first, rest = segs[0], segs[1:]
        here: object = None
        if first == "crate":
            here = self._root(mod)
        elif first == "self":
            here = mod
        elif first == "super":
            here = self._parent(mod)
        elif first != skip_use:
            here = self._in_module(mod, first, hops)
        if here is None:
            here = self._crate(first)
        for seg in rest:
            if isinstance(here, _Module):
                here = (
                    self._parent(here)
                    if seg == "super"
                    else self._in_module(here, seg, hops + 1)
                )
            elif isinstance(here, _Type):
                # no such method: an enum variant, which builds the type
                here = self._method_of(here, seg) or here
            else:
                return None
        return here

    def _method_of(self, owner: _Type, name: str) -> str | None:
        if name in owner.methods:
            return owner.methods[name]
        for trait in owner.traits:
            if name in trait.methods:
                return trait.methods[name]
        return None

    # ── types ──

    def _named_type(self, node, mod: _Module, self_type) -> _Type | None:
        """The project type a type node stands for, seen through wrappers."""
        while node is not None:
            kind = node.type
            if kind == "generic_type":
                name = path_segments(node, mod.src)[-1:]
                if name and name[0] in _WRAPPERS:
                    args = node.child_by_field_name("type_arguments")
                    node = (
                        args.named_children[0] if args and args.named_children else None
                    )
                    continue
            elif kind in ("reference_type", "pointer_type"):
                node = node.child_by_field_name("type")
                continue
            elif kind in ("dynamic_type", "abstract_type"):
                node = node.child_by_field_name("trait")
                continue
            elif kind not in ("type_identifier", "scoped_type_identifier"):
                return None
            segs = path_segments(node, mod.src)
            if segs == ("Self",):
                return self_type
            found = self._resolve(mod, segs)
            return found if isinstance(found, _Type) else None
        return None

    def _returned(self, nid: str) -> _Type | None:
        node, mod, self_type = self.returns.get(nid, (None, None, None))
        return self._named_type(node, mod, self_type) if mod is not None else None

    def _variable(self, name: str, job: _Job) -> _Type | None:
        held = job.env.get(name)
        if held is None or isinstance(held, _Type):
            return held
        declared = held.child_by_field_name("type")  # type: ignore[attr-defined]
        found = self._named_type(declared, job.mod, job.self_type)
        job.env[name] = found
        return found

    def _type_of(self, node, job: _Job) -> _Type | None:
        """The project type of an expression, when it is written down."""
        while node is not None:
            kind = node.type
            if kind == "self":
                return job.self_type
            if kind == "identifier":
                return self._variable(node_text(node, job.mod.src), job)
            if kind == "field_expression":
                owner = self._type_of(node.child_by_field_name("value"), job)
                field = node.child_by_field_name("field")
                if owner is None or field is None:
                    return None
                declared = owner.fields.get(node_text(field, job.mod.src))
                return self._named_type(declared, owner.mod, owner)
            if kind == "struct_expression":
                return self._named_type(
                    node.child_by_field_name("name"), job.mod, job.self_type
                )
            if kind == "call_expression":
                target = self._callee(node, job)
                if isinstance(target, _Type):
                    return target
                if target is not None:
                    return self._returned(target)
                fn = node.child_by_field_name("function")
                if self._wraps(fn, job):
                    args = node.child_by_field_name("arguments").named_children
                    node = args[0] if args else None
                    continue
                field = fn.child_by_field_name("field") if fn is not None else None
                if field is None or node_text(field, job.mod.src) not in _SAME_TYPE:
                    return None
                node = fn.child_by_field_name("value")
                continue
            if kind in (
                "reference_expression",
                "try_expression",
                "await_expression",
                "parenthesized_expression",
                "unary_expression",
            ):
                node = node.child_by_field_name("value") or (
                    node.named_children[-1] if node.named_children else None
                )
                continue
            return None
        return None

    @staticmethod
    def _wraps(fn, job: _Job) -> bool:
        """`Box::new`, `Some`: the result stands for the argument."""
        if fn is None or fn.type not in ("identifier", "scoped_identifier"):
            return False
        path = path_segments(fn, job.mod.src)
        if len(path) == 1:
            return path[0] in ("Some", "Ok")
        return path[-1] == "new" and path[-2] in _WRAPPERS

    # ── pass 2: edges ──

    def _path_target(self, segs, job: _Job):
        if len(segs) == 1 and segs[0] in job.local:
            return job.local[segs[0]]
        if len(segs) == 1 and segs[0] in job.env:
            return None  # a variable holding a closure
        if segs[0] == "Self" and job.self_type is not None:
            if len(segs) == 1:
                return job.self_type
            return self._method_of(job.self_type, segs[1]) or job.self_type
        return self._resolve(job.mod, segs)

    def _callee(self, call, job: _Job):
        fn = call.child_by_field_name("function")
        if fn is not None and fn.type == "generic_function":
            fn = fn.child_by_field_name("function")
        if fn is None:
            return None
        if fn.type == "field_expression":
            owner = self._type_of(fn.child_by_field_name("value"), job)
            field = fn.child_by_field_name("field")
            if owner is None or field is None:
                return None
            return self._method_of(owner, node_text(field, job.mod.src))
        if fn.type in ("identifier", "scoped_identifier"):
            return self._path_target(path_segments(fn, job.mod.src), job)
        return None

    def _link(self, job: _Job, target, line: int) -> None:
        """One resolved call: an edge to the function, or to the type it builds."""
        self.g.stats["resolved"] += 1
        if isinstance(target, _Type):
            self.g._edge(job.owner, target.id, "instantiates", line, 1)
            return
        self.g._edge(job.owner, target, "calls", line, 1)
        owner_id, _, name = target.rpartition(".")
        trait = self._traits().get(owner_id)
        for impl in trait.impls if trait is not None else ():
            if name in impl.methods:
                self.g._edge(job.owner, impl.methods[name], "calls", line, 2, "medium")

    def _traits(self) -> dict[str, _Type]:
        if self._trait_ids is None:
            self._trait_ids = {
                t.id: t
                for m in self.modules.values()
                for t in m.types.values()
                if t.is_trait
            }
        return self._trait_ids

    def _call(self, job: _Job, target, line: int, segs, method: str | None) -> None:
        self.g.stats["calls"] += 1
        if isinstance(target, (str, _Type)):
            self._link(job, target, line)
        elif method is not None:
            self.g.unknown_method(job.owner, method, line)
        else:
            # Some(..) / Ok(..) and friends come from the prelude
            known = len(segs) > 1 or segs[0][:1].isupper()
            self.g.stats["external" if known else "unknown_name"] += 1

    def _walk(self, job: _Job) -> None:
        stack = [job.node] if job.node is not None else []
        while stack:
            node = stack.pop()
            kind = node.type
            if kind == "function_item":
                name = function_name(node, job.mod.src)
                job.local[name] = self._function(
                    job.owner, "function", node, job.mod, job.self_type
                )
                continue
            if kind == "use_declaration":
                self._index_use(node, job.mod)
                continue
            if kind in ("token_tree", "attribute_item"):
                if kind == "token_tree":
                    self._walk_tokens(node, job)
                continue
            if kind == "let_declaration":
                self._bind(node, job)
            elif kind == "call_expression":
                self._visit_call(node, job)
            elif kind == "struct_expression":
                built = self._type_of(node, job)
                if built is not None:
                    self.g._edge(
                        job.owner, built.id, "instantiates", node_line(node), 1
                    )
            elif kind in ("identifier", "scoped_identifier"):
                self._visit_name(node, job)
                continue
            # source order (the stack is LIFO): a helper is bound before its use
            stack.extend(reversed(node.children))

    def _bind(self, node, job: _Job) -> None:
        pattern = node.child_by_field_name("pattern")
        if pattern is None or pattern.type != "identifier":
            return
        declared = node.child_by_field_name("type")
        job.env[node_text(pattern, job.mod.src)] = (
            self._named_type(declared, job.mod, job.self_type)
            if declared is not None
            else self._type_of(node.child_by_field_name("value"), job)
        )

    def _visit_call(self, node, job: _Job) -> None:
        fn = node.child_by_field_name("function")
        if fn is not None and fn.type == "generic_function":
            fn = fn.child_by_field_name("function")
        if fn is None:
            return
        field = (
            fn.child_by_field_name("field") if fn.type == "field_expression" else None
        )
        method = node_text(field, job.mod.src) if field is not None else None
        if method is None and fn.type not in ("identifier", "scoped_identifier"):
            return
        segs = path_segments(fn, job.mod.src) if method is None else ()
        self._call(job, self._callee(node, job), node_line(node), segs, method)

    def _visit_name(self, node, job: _Job) -> None:
        """A function named without being called, such as `map(parse)`."""
        parent = node.parent
        if parent is None or parent.type not in (
            "arguments", "let_declaration", "field_initializer", "array_expression",
        ):  # fmt: skip
            return
        target = self._path_target(path_segments(node, job.mod.src), job)
        if isinstance(target, str) and target != job.owner:
            self.g._edge(job.owner, target, "references", node_line(node), 1)

    def _walk_tokens(self, tree, job: _Job) -> None:
        """Calls written inside a macro, where there is no syntax tree."""
        stack = [tree]
        while stack:
            tokens = stack.pop().children
            for i, tok in enumerate(tokens):
                if tok.type == "token_tree":
                    stack.append(tok)
                    called = tok.children and tok.children[0].type == "("
                    if called and i and tokens[i - 1].type == "identifier":
                        self._token_call(tokens, i - 1, job)

    def _token_call(self, tokens, at: int, job: _Job) -> None:
        src, line = job.mod.src, node_line(tokens[at])
        segs = [node_text(tokens[at], src)]
        i = at
        while i >= 2 and tokens[i - 1].type == "::":
            segs.insert(0, node_text(tokens[i - 2], src))
            i -= 2
        if i >= 1 and tokens[i - 1].type == ".":
            owner = None
            simple = i >= 2 and (i < 3 or tokens[i - 3].type not in (".", "::"))
            if simple and tokens[i - 2].type in ("identifier", "self"):
                owner = self._type_of(tokens[i - 2], job)
            target = self._method_of(owner, segs[-1]) if owner is not None else None
            self._call(job, target, line, (), segs[-1])
            return
        self._call(job, self._path_target(tuple(segs), job), line, segs, None)


def load_rust(g, files, node_cls, mod_cls) -> None:
    """Add every Rust file in *files* to CallGraph *g*."""
    _Loader(g, node_cls, mod_cls).add_files(files)
