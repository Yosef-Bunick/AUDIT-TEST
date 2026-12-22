"""C and C++ side of ``callgraph`` — fills the same CallGraph from tree-sitter.

Nodes: a module per file, each class / struct, every function and method. A
header and its source share a prefix (``shape.h`` + ``shape.cpp`` →
``shape.Circle.area``). Edges:

  calls         ``f(x)``, ``ns::f(x)``, ``Class::make()``, ``value.method()``
  instantiates  ``T x(..)``, ``T(..)``, ``new T``, ``make_unique<T>(..)``
  references    a function passed by name (``std::thread t(worker)``)

Names are looked up as the language does: the class and its bases, enclosing
namespaces from the inside out, then ``using``. Functions with internal
linkage are visible in their own file only. A method call resolves when the
receiver's type is written down (parameters, declarations, fields, return
types), seen through pointers, smart pointers and containers. Overloads are
told apart by argument count; when several still fit, each gets a level 2
edge, as does every override of a virtual method. Macros are not expanded and
the arguments of a template stay unknown.
"""

from pathlib import Path, PurePosixPath

from audit_code.adapters.cpp.phd import (
    PARSER,
    TEST_MACROS,
    declared_function,
    function_path,
    has_specifier,
    in_anonymous_namespace,
    name_segments,
)
from audit_code.adapters.cpp.source import HEADER_EXTENSIONS
from audit_code.core.audit_shared import configured_encoding
from audit_code.engines.polyglot.treepack import node_line, node_text, read_source

_SOURCE_DIRS = frozenset({"src", "include", "inc", "source"})
_CLASSES = frozenset({"class_specifier", "struct_specifier", "union_specifier"})
# Types that stand for what they hold.
_HOLDERS = frozenset(
    {"unique_ptr", "shared_ptr", "weak_ptr", "optional", "reference_wrapper",
     "vector", "array", "deque", "list", "span", "initializer_list"}
)  # fmt: skip
# Calls that hand back their object, or what it holds.
_SAME_TYPE = frozenset({"get", "lock", "value", "front", "back", "at", "top"})
_MAKERS = frozenset({"make_unique", "make_shared", "static_cast", "dynamic_cast"})
_PARAMETERS = frozenset({"parameter_declaration", "optional_parameter_declaration"})
_TRANSPARENT = frozenset(
    {"template_declaration", "linkage_specification", "declaration_list",
     "preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif",
     "preproc_elifdef", "ERROR"}
)  # fmt: skip

Path_ = tuple[str, ...]


class _Fn:
    __slots__ = ("id", "rel", "local", "least", "most", "returns", "scope")

    def __init__(self, fid, rel, local, least, most, returns, scope):
        self.id, self.rel, self.local = fid, rel, local
        self.least, self.most = least, most  # argument counts it accepts
        self.returns, self.scope = returns, scope  # (type node, src), Path_


class _Class:
    __slots__ = ("id", "path", "fields", "methods", "bases", "derived", "base_names")

    def __init__(self, cid: str, path: Path_):
        self.id, self.path = cid, path
        self.fields: dict[str, tuple[object, bytes]] = {}
        self.methods: dict[str, list[_Fn]] = {}
        self.base_names: list[Path_] = []
        self.bases: list[_Class] = []
        self.derived: list[_Class] = []


class _File:
    __slots__ = ("id", "prefix", "rel", "src", "gmod", "using", "aliases")

    def __init__(self, fid, prefix, rel, src, gmod):
        self.id, self.prefix, self.rel, self.src = fid, prefix, rel, src
        self.gmod = gmod
        self.using: list[Path_] = []  # using namespace a::b
        self.aliases: dict[str, Path_] = {}  # using a::b::f


class _Job:
    """A body to walk: who owns the calls, and the scope they are made in."""

    __slots__ = ("owner", "nodes", "file", "scope", "cls", "env")

    def __init__(self, owner, nodes, file, scope, cls=None):
        self.owner, self.nodes, self.file = owner, nodes, file
        self.scope, self.cls = scope, cls
        self.env: dict[str, _Class | None] = {}


class _Loader:
    def __init__(self, g, node_cls, mod_cls):
        self.g, self.Node, self.Mod = g, node_cls, mod_cls
        self.functions: dict[Path_, list[_Fn]] = {}
        self.classes: dict[Path_, _Class] = {}
        self.pending: list[tuple[object, _File, Path_]] = []
        self.jobs: list[_Job] = []

    # ── pass 1: files, classes and functions ──

    def add_files(self, files: list[Path]) -> None:
        encoding = configured_encoding(self.g.root)
        # Sources first, so `shape` is shape.cpp and the header is `shape.h`.
        for path in sorted(files, key=lambda p: (p.suffix in HEADER_EXTENSIONS, p)):
            rel = path.resolve().relative_to(self.g.root).as_posix()
            src = read_source(path, encoding)
            if src is None:
                self.g.skipped.append((rel, "unreadable"))
                continue
            text = src.decode("utf-8")
            parts = PurePosixPath(rel).with_suffix("").parts
            while len(parts) > 1 and parts[0] in _SOURCE_DIRS:
                parts = parts[1:]
            prefix = name = ".".join(parts)
            if name in self.g.nodes:
                name = prefix + path.suffix
            if name in self.g.nodes:
                name = rel
            gmod = self.Mod(name, rel, False, text, None)
            self.g.mods[name] = gmod
            self.g.nodes[name] = self.Node(
                name, "module", parts[-1], gmod, 1, text.count("\n") + 1
            )
            file = _File(name, prefix, rel, src, gmod)
            self._index(PARSER.parse(src).root_node, file, (), file.prefix)
        self._link_bases()
        for node, file, scope in self.pending:
            self._function(node, file, scope)
        for job in self.jobs:
            self.g._guarded(job.file.rel, job.owner, self._walk, job)

    def _add(self, parent: str, kind: str, name: str, file: _File, node) -> str:
        nid = f"{parent}.{name}"
        if nid in self.g.nodes:  # an overload, or the other half of an #if
            nid = f"{nid}@{node_line(node)}"
        while nid in self.g.nodes:
            nid += "'"
        self.g.nodes[nid] = self.Node(
            nid, kind, name, file.gmod, node_line(node), node.end_point[0] + 1
        )
        return nid

    def _index(self, container, file: _File, scope: Path_, parent: str) -> None:
        loose = []
        for item in container.named_children:
            kind = item.type
            if kind in _TRANSPARENT:
                self._index(item, file, scope, parent)
            elif kind == "namespace_definition":
                name = item.child_by_field_name("name")
                body = item.child_by_field_name("body")
                inner = self._namespace(name, file) if name is not None else ()
                if body is not None:
                    self._index(body, file, scope + inner, parent)
            elif kind == "function_definition":
                self.pending.append((item, file, scope))
            elif kind == "using_declaration":
                path = self._using(item, file)
                if path and "namespace" in {c.type for c in item.children}:
                    file.using.append(path)
                elif path:
                    file.aliases[path[-1]] = path
            elif kind in _CLASSES:
                self._class(item, file, scope, parent)
            elif kind in ("declaration", "type_definition"):
                defined = item.child_by_field_name("type")
                if defined is not None and defined.type in _CLASSES:
                    self._class(defined, file, scope, parent)
                loose.append(item)
            elif not kind.startswith("preproc_") and kind != "comment":
                loose.append(item)
        if loose:
            self.jobs.append(_Job(file.id, loose, file, scope))

    @staticmethod
    def _namespace(name, file: _File) -> Path_:
        """`a::b` in `namespace a::b {`."""
        return tuple(p.strip() for p in node_text(name, file.src).split("::"))

    @staticmethod
    def _using(item, file: _File) -> Path_:
        named = [c for c in item.named_children if "identifier" in c.type]
        return name_segments(named[-1], file.src) if named else ()

    def _class(self, item, file: _File, scope: Path_, parent: str) -> None:
        name, body = item.child_by_field_name("name"), item.child_by_field_name("body")
        if body is None:
            return  # a forward declaration
        segs = name_segments(name, file.src) if name is not None else ()
        if not segs:
            self._index(body, file, scope, parent)
            return
        cid = self._add(parent, "class", segs[-1], file, item)
        cls = _Class(cid, scope + segs)
        self.classes.setdefault(cls.path, cls)
        for child in item.named_children:
            if child.type == "base_class_clause":
                cls.base_names += [
                    name_segments(b, file.src)
                    for b in child.named_children
                    if b.type.endswith(("identifier", "template_type"))
                ]
        self._members(body, file, cls)

    def _members(self, body, file: _File, cls: _Class) -> None:
        for member in body.named_children:
            kind = member.type
            if kind in _TRANSPARENT:
                self._members(member, file, cls)
            elif kind == "function_definition":
                self.pending.append((member, file, cls.path))
            elif kind in _CLASSES:
                self._class(member, file, cls.path, cls.id)
            elif kind == "field_declaration":
                self._field(member, file, cls)

    def _field(self, member, file: _File, cls: _Class) -> None:
        declared = member.child_by_field_name("type")
        if declared is not None and declared.type in _CLASSES:
            self._class(declared, file, cls.path, cls.id)
        found = declared_function(member)
        if found is None:
            for d in member.children_by_field_name("declarator"):
                name = _declared_name(d, file.src)
                if name:
                    cls.fields[name] = (declared, file.src)
            return
        # `= 0` has no definition anywhere, so the declaration is the node
        if member.child_by_field_name("default_value") is not None:
            name = name_segments(found.child_by_field_name("declarator"), file.src)[-1]
            nid = self._add(cls.id, "method", name, file, member)
            least, most = _arity(found)
            cls.methods.setdefault(name, []).append(
                _Fn(nid, file.rel, False, least, most, (declared, file.src), cls.path)
            )

    def _link_bases(self) -> None:
        for cls in self.classes.values():
            for name in cls.base_names:
                base = self._find_class(name, cls.path[:-1], None)
                if base is not None and base is not cls:
                    cls.bases.append(base)
                    base.derived.append(cls)

    def _function(self, node, file: _File, scope: Path_) -> None:
        found = declared_function(node)
        path = function_path(node, file.src)
        if found is None or not path:
            return
        cls = self.classes.get(scope)
        if cls is None and len(path) > 1:  # `int Circle::area() {` out of class
            cls = self._find_class(path[:-1], scope, file)
        name = path[-1]
        if path[0] in TEST_MACROS:
            params = found.child_by_field_name("parameters")
            name = "_".join(node_text(p, file.src) for p in params.named_children)
        kind = "method" if cls is not None else "function"
        nid = self._add(
            cls.id if cls is not None else file.prefix, kind, name, file, node
        )
        local = cls is None and (
            has_specifier(node, file.src, "static") or in_anonymous_namespace(node)
        )
        least, most = _arity(found)
        returned = (node.child_by_field_name("type"), file.src)
        full = cls.path if cls is not None else scope + path[:-1]
        fn = _Fn(nid, file.rel, local, least, most, returned, full)
        if cls is not None:
            cls.methods.setdefault(name, []).append(fn)
        else:
            self.functions.setdefault((*full, name), []).append(fn)
        body = [
            c
            for c in node.named_children
            if c.type
            in ("compound_statement", "field_initializer_list", "try_statement")
        ]
        job = _Job(nid, body, file, full, cls)
        params = found.child_by_field_name("parameters")
        for param in params.named_children if params is not None else ():
            if param.type in _PARAMETERS:
                self._declare(param, job)
        self.jobs.append(job)

    # ── names ──

    def _scopes(self, name: Path_, scope: Path_, file: _File | None):
        """Every full name *name* can mean, innermost scope first."""
        if name[:1] == ("",):  # ::name
            yield name[1:]
            return
        for end in range(len(scope), -1, -1):
            yield scope[:end] + name
        if file is not None:
            alias = file.aliases.get(name[0])
            if alias is not None:
                yield alias + name[1:]
            for used in file.using:
                yield used + name
                for end in range(len(scope), 0, -1):
                    yield scope[:end] + used + name

    def _find_class(self, name: Path_, scope: Path_, file) -> _Class | None:
        for full in self._scopes(name, scope, file):
            if full in self.classes:
                return self.classes[full]
        return None

    def _find_functions(self, name: Path_, job: _Job, count: int) -> list[_Fn]:
        if len(name) == 1 and job.cls is not None:
            found = self._methods(job.cls, name[0], count)
            if found:
                return found
        for full in self._scopes(name, job.scope, job.file):
            here = job.file.rel
            visible = [
                f for f in self.functions.get(full, ()) if not f.local or f.rel == here
            ]
            if visible:
                own = [f for f in visible if f.rel == here]
                return _fitting(own or visible, count)
            if len(full) > 1 and full[:-1] in self.classes:
                found = self._methods(self.classes[full[:-1]], full[-1], count)
                if found:
                    return found
        return []

    def _methods(self, cls: _Class, name: str, count: int) -> list[_Fn]:
        """The methods a call on *cls* can mean, from it or its nearest base."""
        seen, queue = set(), [cls]
        while queue:
            here = queue.pop(0)
            if here.id in seen:
                continue
            seen.add(here.id)
            if name in here.methods:
                return _fitting(here.methods[name], count)
            queue += here.bases
        return []

    def _overrides(self, cls: _Class, name: str, count: int) -> list[_Fn]:
        found, seen, queue = [], {cls.id}, list(cls.derived)
        while queue:
            here = queue.pop(0)
            if here.id in seen:
                continue
            seen.add(here.id)
            if name in here.methods:
                found += _fitting(here.methods[name], count)
            queue += here.derived
        return found

    # ── types ──

    def _named_type(self, node, src: bytes, scope: Path_, file) -> _Class | None:
        """The project class a type node stands for, seen through holders."""
        while node is not None:
            if node.type in ("type_descriptor", "sized_type_specifier"):
                node = node.child_by_field_name("type")
                continue
            if node.type in _CLASSES:  # C's `struct point p`
                node = node.child_by_field_name("name")
                continue
            inner = node
            while inner is not None and inner.type == "qualified_identifier":
                inner = inner.child_by_field_name("name")
            if inner is not None and inner.type == "template_type":
                if name_segments(inner, src)[-1:][0] in _HOLDERS:
                    args = inner.child_by_field_name("arguments")
                    node = (
                        args.named_children[0] if args and args.named_children else None
                    )
                    continue
            if node.type not in (
                "type_identifier",
                "qualified_identifier",
                "template_type",
                "identifier",
            ):
                return None
            return self._find_class(name_segments(node, src), scope, file)
        return None

    def _type_of(self, node, job: _Job) -> _Class | None:
        """The project class of an expression, when it is written down."""
        src = job.file.src
        while node is not None:
            kind = node.type
            if kind == "this":
                return job.cls
            if kind == "identifier":
                name = node_text(node, src)
                if name in job.env:
                    return job.env[name]
                return self._field_type(job.cls, name)
            if kind == "field_expression":
                owner = self._type_of(node.child_by_field_name("argument"), job)
                field = node.child_by_field_name("field")
                return self._field_type(owner, node_text(field, src))
            if kind == "new_expression":
                return self._named_type(
                    node.child_by_field_name("type"), src, job.scope, job.file
                )
            if kind == "compound_literal_expression":
                return self._named_type(
                    node.child_by_field_name("type"), src, job.scope, job.file
                )
            if kind == "call_expression":
                made = self._constructed(node, job)
                if made is not None:
                    return made
                fn = node.child_by_field_name("function")
                field = fn.child_by_field_name("field") if fn is not None else None
                if field is not None and node_text(field, src) in _SAME_TYPE:
                    owner = self._type_of(fn.child_by_field_name("argument"), job)
                    if owner is None or not self._methods(
                        owner, node_text(field, src), -1
                    ):
                        return owner
                targets, _owner = self._targets(node, job)
                if len({f.returns for f in targets}) != 1:
                    return None
                returned, its_src = targets[0].returns
                return self._named_type(returned, its_src, targets[0].scope, job.file)
            node = node.child_by_field_name("argument") or (
                node.named_children[0]
                if kind == "parenthesized_expression" and node.named_children
                else None
            )
        return None

    def _field_type(self, cls: _Class | None, name: str) -> _Class | None:
        seen: set[str] = set()
        queue = [cls] if cls is not None else []
        while queue:
            here = queue.pop(0)
            if here.id in seen:
                continue
            seen.add(here.id)
            if name in here.fields:
                declared, src = here.fields[name]
                return self._named_type(declared, src, here.path, None)
            queue += here.bases
        return None

    # ── pass 2: edges ──

    def _constructed(self, call, job: _Job) -> _Class | None:
        """The class built by `T(..)`, `ns::T(..)` or `make_unique<T>(..)`."""
        fn = call.child_by_field_name("function")
        if fn is None or fn.type not in (
            "identifier",
            "qualified_identifier",
            "template_function",
        ):
            return None
        path, src = name_segments(fn, job.file.src), job.file.src
        if path[-1] in _MAKERS:
            while fn is not None and fn.type == "qualified_identifier":
                fn = fn.child_by_field_name("name")
            args = fn.child_by_field_name("arguments") if fn is not None else None
            first = args.named_children[0] if args and args.named_children else None
            return self._named_type(first, src, job.scope, job.file)
        if len(path) == 1 and path[0] in job.env:
            return None
        return self._find_class(path, job.scope, job.file)

    def _targets(self, call, job: _Job) -> tuple[list[_Fn], _Class | None]:
        """What a call can reach, and the receiver's class for a method call."""
        fn = call.child_by_field_name("function")
        args = call.child_by_field_name("arguments")
        count = _count(args)
        if fn is None:
            return [], None
        if fn.type == "field_expression":
            field = fn.child_by_field_name("field")
            owner = self._type_of(fn.child_by_field_name("argument"), job)
            if owner is None or field is None:
                return [], None
            name = name_segments(field, job.file.src)[-1]
            return self._methods(owner, name, count), owner
        if fn.type not in ("identifier", "qualified_identifier", "template_function"):
            return [], None
        path = name_segments(fn, job.file.src)
        if len(path) == 1 and path[0] in job.env:
            return [], None  # a lambda or a function pointer
        found = self._find_functions(path, job, count)
        # an unqualified call in a method dispatches on `this`
        return found, job.cls if len(path) == 1 else None

    def _walk(self, job: _Job) -> None:
        stack = list(reversed(job.nodes))
        while stack:
            node = stack.pop()
            kind = node.type
            if kind in _CLASSES or kind == "function_definition":
                continue  # indexed on its own
            if kind == "declaration":
                self._declare(node, job)
            elif kind == "for_range_loop":
                self._declare(node, job)
            elif kind == "call_expression":
                self._visit_call(node, job)
            elif kind in ("new_expression", "compound_literal_expression"):
                self._build(self._type_of(node, job), node, job)
            elif kind == "identifier" and node.parent is not None:
                self._visit_name(node, job)
            # source order (the stack is LIFO): a variable is bound before its use
            stack.extend(reversed(node.children))

    def _declare(self, node, job: _Job) -> None:
        """Bind the names a declaration, parameter or range-for introduces."""
        src = job.file.src
        declared = node.child_by_field_name("type")
        is_auto = declared is not None and declared.type == "placeholder_type_specifier"
        cls = None if is_auto else self._named_type(declared, src, job.scope, job.file)
        for d in node.children_by_field_name("declarator"):
            name = _declared_name(d, src)
            if not name:
                continue
            value = d.child_by_field_name("value")
            if node.type == "for_range_loop":
                value = node.child_by_field_name("right")
            job.env[name] = self._type_of(value, job) if is_auto else cls
            plain = d.type in ("identifier", "init_declarator") and (
                d.type == "identifier"
                or d.child_by_field_name("declarator").type == "identifier"
            )
            held = declared is not None and _is_holder(declared, src)
            if node.type == "declaration" and plain and cls is not None and not held:
                copied = value is not None and value.type not in (
                    "argument_list",
                    "initializer_list",
                )
                if not copied:
                    self._build(cls, node, job, value)

    def _build(self, cls: _Class | None, node, job: _Job, args=None) -> None:
        if cls is None:
            return
        line = node_line(node)
        self.g._edge(job.owner, cls.id, "instantiates", line, 1)
        args = args or node.child_by_field_name("arguments")
        ctors = _fitting(cls.methods.get(cls.path[-1], []), _count(args))
        self._edges(job, ctors, line)

    def _edges(self, job: _Job, targets: list[_Fn], line: int) -> None:
        sure = len(targets) == 1
        for t in targets:
            if sure:
                self.g._edge(job.owner, t.id, "calls", line, 1)
            else:
                self.g._edge(job.owner, t.id, "calls", line, 2, "medium")

    def _visit_call(self, node, job: _Job) -> None:
        fn = node.child_by_field_name("function")
        if fn is None:
            return
        stats, line = self.g.stats, node_line(node)
        stats["calls"] += 1
        made = self._constructed(node, job)
        targets, owner = ([], None) if made else self._targets(node, job)
        if targets:
            stats["resolved"] += 1
            self._edges(job, targets, line)
            if owner is not None:
                name = targets[0].id.rpartition(".")[2].partition("@")[0]
                count = _count(node.child_by_field_name("arguments"))
                for t in self._overrides(owner, name, count):
                    self.g._edge(job.owner, t.id, "calls", line, 2, "medium")
            return
        if made is not None:
            stats["resolved"] += 1
            self._build(made, node, job)
        elif fn.type == "field_expression":
            name = name_segments(fn.child_by_field_name("field"), job.file.src)[-1]
            self.g.unknown_method(job.owner, name, line)
        else:
            qualified = fn.type == "qualified_identifier"
            stats["external" if qualified else "unknown_name"] += 1

    def _visit_name(self, node, job: _Job) -> None:
        """A function named without being called, such as a callback."""
        parent = node.parent
        while parent.type in ("pointer_expression", "qualified_identifier"):
            node, parent = parent, parent.parent
        if parent.type not in ("argument_list", "init_declarator", "initializer_list"):
            return
        if parent.type == "init_declarator" and (
            parent.child_by_field_name("value") != node
        ):
            return
        if node.type == "pointer_expression":
            node = node.child_by_field_name("argument")
        path = name_segments(node, job.file.src)
        if len(path) == 1 and path[0] in job.env:
            return
        for t in self._find_functions(path, job, -1):
            if t.id != job.owner:
                self.g._edge(job.owner, t.id, "references", node_line(node), 1)


def _declared_name(node, src: bytes) -> str:
    """The variable a declarator introduces, under any `*`, `&`, `[]`, `=`."""
    while node is not None and node.type not in ("identifier", "field_identifier"):
        if node.type == "function_declarator":
            return ""
        node = node.child_by_field_name("declarator") or (
            node.named_children[0]
            if node.type == "reference_declarator" and node.named_children
            else None
        )
    return node_text(node, src) if node is not None else ""


def _is_holder(declared, src: bytes) -> bool:
    return name_segments(declared, src)[-1] in _HOLDERS


def _count(args) -> int:
    """Arguments in a call; -1 when there is no list to count."""
    if args is None:
        return 0
    if args.type not in ("argument_list", "initializer_list"):
        return -1
    return sum(c.type != "comment" for c in args.named_children)


def _arity(declarator) -> tuple[int, int]:
    """The fewest and most arguments a function takes."""
    params = declarator.child_by_field_name("parameters")
    if params is None:
        return 0, 0
    kinds = [c.type for c in params.named_children if c.type != "comment"]
    if any(c.type == "..." for c in params.children) or any(
        k.startswith("variadic") for k in kinds
    ):
        return kinds.count("parameter_declaration"), 1 << 30
    most = sum(k in _PARAMETERS for k in kinds)
    # f(void)
    only = params.named_children[0] if most == 1 else None
    if only is not None and only.text == b"void":
        return 0, 0
    return kinds.count("parameter_declaration"), most


def _fitting(fns: list[_Fn], count: int) -> list[_Fn]:
    """The overloads that take *count* arguments; all of them when none do."""
    if count < 0:
        return fns
    return [f for f in fns if f.least <= count <= f.most] or fns


def load_cpp(g, files, node_cls, mod_cls) -> None:
    """Add every C and C++ file in *files* to CallGraph *g*."""
    _Loader(g, node_cls, mod_cls).add_files(files)
