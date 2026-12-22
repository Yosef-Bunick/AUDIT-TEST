"""AST-based C/C++ PhD rules via tree-sitter.

* cpp-ast-shell-call — a command run through the shell (HIGH), or another
  program launched with exec* (MEDIUM).
* cpp-ast-unsafe-string — unbounded C string functions.
* cpp-ast-sql-concat — SQL glued together with `+` and handed to a query call.
* cpp-ast-empty-catch, cpp-ast-goto, cpp-ast-unsafe-cast.
* cpp-ast-using-namespace-header — leaks into every includer.
* cpp-ast-global-init-call — a namespace-scope variable initialised by a
  call: the order across translation units is undefined.
* cpp-ast-lock-order — two functions take the same locks in opposite order.
* cpp-ast-duplicate-fn — the same function body written twice.
* cpp-ast-hardcoded-const, cpp-ast-god-func — hygiene.
* cpp-ast-test-no-assert — a gtest / Catch2 / doctest case with no check.
"""

import re
from pathlib import Path

import tree_sitter as ts
import tree_sitter_cpp as tscpp

from audit_code.adapters.cpp.source import (
    EXTENSIONS as SOURCE_EXTENSIONS,
)
from audit_code.adapters.cpp.source import (
    HEADER_EXTENSIONS,
    UNIT_EXTENSIONS,
    is_test_file,
)
from audit_code.core.models import Finding, Severity
from audit_code.engines.polyglot import treepack
from audit_code.engines.polyglot.treepack import (
    GOD_FUNCTION_LINES,
    Pack,
    Unit,
    ancestors,
    has_code,
    line_span,
    node_line,
    node_text,
    walk,
)

PARSER = ts.Parser(ts.Language(tscpp.language()))
EXTENSIONS = frozenset(SOURCE_EXTENSIONS)

_SHELL = frozenset({"system", "popen", "_popen", "_wsystem"})
_EXEC = frozenset({"execl", "execlp", "execle", "execv", "execvp", "execvpe"})
_UNSAFE_STR = frozenset({"gets", "strcpy", "strcat", "sprintf", "vsprintf"})
_UNSAFE_CASTS = frozenset({"reinterpret_cast", "const_cast"})
_KNOB = re.compile(r"^(?:MAX_|MIN_|TIMEOUT|THRESHOLD|LIMIT|COOLDOWN|RETRY|BATCH|POOL)")
_SQL = re.compile(r'^"\s*(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER)\b', re.I)
_QUERY_CALLS = frozenset(
    {
        "exec", "execute", "query", "prepare", "executeQuery", "executeUpdate",
        "sqlite3_exec", "sqlite3_prepare", "sqlite3_prepare_v2", "mysql_query",
        "mysql_real_query", "PQexec", "PQprepare", "SQLExecDirect",
    }
)  # fmt: skip
_GUARDS = frozenset({"lock_guard", "unique_lock", "scoped_lock"})
TEST_MACROS = frozenset(
    {"TEST", "TEST_F", "TEST_P", "TYPED_TEST", "TEST_CASE", "SCENARIO"}
)
_ASSERTS = re.compile(
    r"\b(?:EXPECT_|ASSERT_|CHECK|REQUIRE|FAIL|SUCCEED|GTEST_SKIP|SKIP)\w*\s*\("
    r"|\b\w*(?:assert|check|verify|expect)\w*\s*\(",
    re.I,
)
# Scopes a namespace-scope declaration may sit in.
_NAMESPACE_SCOPE = frozenset(
    {
        "translation_unit", "namespace_definition", "declaration_list",
        "linkage_specification", "preproc_if", "preproc_ifdef", "preproc_else",
        "preproc_elif", "init_declarator", "declaration",
    }
)  # fmt: skip
_KEPT = re.compile(r"\b(?:unused|used|constructor|destructor|maybe_unused)\b")


# ── reading the tree ──────────────────────────────────────────────────────


def name_segments(node, src: bytes) -> tuple[str, ...]:
    """`a::b<T>::c` as segments, template arguments dropped."""
    if node.type == "qualified_identifier":
        scope = node.child_by_field_name("scope")
        name = node.child_by_field_name("name")
        head = name_segments(scope, src) if scope is not None else ()
        return head + (name_segments(name, src) if name is not None else ())
    if node.type in ("template_function", "template_type", "template_method"):
        name = node.child_by_field_name("name")
        return name_segments(name, src) if name is not None else ()
    return (node_text(node, src),)


def callee_path(call, src: bytes) -> tuple[str, ...]:
    """The called name as segments; () for a method or a computed callee."""
    fn = call.child_by_field_name("function")
    if fn is None or fn.type not in (
        "identifier",
        "qualified_identifier",
        "template_function",
    ):
        return ()
    return name_segments(fn, src)


def method_name(call, src: bytes) -> str | None:
    """`x.name(...)` / `p->name(...)` gives name; None for anything else."""
    fn = call.child_by_field_name("function")
    field = fn.child_by_field_name("field") if fn is not None else None
    if fn is None or fn.type != "field_expression" or field is None:
        return None
    return name_segments(field, src)[-1]


def declared_function(node):
    """The function_declarator of a function_definition, under any `*` / `&`."""
    decl = node.child_by_field_name("declarator")
    while decl is not None and decl.type != "function_declarator":
        decl = decl.child_by_field_name("declarator") or next(
            (c for c in decl.named_children if c.type.endswith("_declarator")), None
        )
    return decl


def function_path(node, src: bytes) -> tuple[str, ...]:
    """The name a function_definition defines: ("S", "m") for `int S::m()`."""
    decl = declared_function(node)
    name = decl.child_by_field_name("declarator") if decl is not None else None
    return name_segments(name, src) if name is not None else ()


def function_name(node, src: bytes) -> str:
    return "::".join(function_path(node, src)) or "?"


def in_class(node) -> bool:
    return any(a.type == "field_declaration_list" for a in ancestors(node))


def in_anonymous_namespace(node) -> bool:
    return any(
        a.type == "namespace_definition" and a.child_by_field_name("name") is None
        for a in ancestors(node)
    )


def has_specifier(node, src: bytes, *words: str) -> bool:
    return any(
        c.type in ("storage_class_specifier", "type_qualifier")
        and node_text(c, src) in words
        for c in node.children
    )


# ── rules ─────────────────────────────────────────────────────────────────


def _called_function(node, unit: Unit) -> str:
    """The plain or `std::` name called; "" for methods and other namespaces."""
    path = callee_path(node, unit.src)
    return path[-1] if path[:-1] in ((), ("std",), ("",)) and path else ""


def _shell_call(node, unit: Unit) -> None:
    name = _called_function(node, unit)
    if name in _SHELL:
        unit.report(
            "cpp-ast-shell-call",
            Severity.HIGH,
            f"{name}() executes a shell command — injection risk",
            node,
        )
    elif name in _EXEC:
        unit.report(
            "cpp-ast-shell-call",
            Severity.MEDIUM,
            f"{name}() launches another program — validate its path and arguments",
            node,
        )


def _unsafe_string(node, unit: Unit) -> None:
    name = _called_function(node, unit)
    if name in _UNSAFE_STR:
        unit.report(
            "cpp-ast-unsafe-string",
            Severity.HIGH,
            f"{name}() has no bounds check — buffer overflow risk",
            node,
        )


def _unsafe_cast(node, unit: Unit) -> None:
    name = _called_function(node, unit)
    if name in _UNSAFE_CASTS:
        unit.report(
            "cpp-ast-unsafe-cast",
            Severity.MEDIUM,
            f"{name} subverts the type system — isolate and justify",
            node,
        )


def _sql_concat(node, unit: Unit) -> None:
    name = method_name(node, unit.src) or "".join(callee_path(node, unit.src)[-1:])
    args = node.child_by_field_name("arguments")
    if name not in _QUERY_CALLS or args is None:
        return
    for arg in args.named_children:
        for n in walk(arg):
            if n.type == "binary_expression" and any(
                c.type == "string_literal" and _SQL.match(unit.text(c)) for c in walk(n)
            ):
                unit.report(
                    "cpp-ast-sql-concat",
                    Severity.HIGH,
                    f"SQL built by concatenation and passed to {name}() — "
                    "injection risk, bind the values as parameters",
                    node,
                )
                return


def _empty_catch(node, unit: Unit) -> None:
    body = node.child_by_field_name("body")
    if body is not None and not has_code(body):
        unit.report(
            "cpp-ast-empty-catch",
            Severity.HIGH,
            "empty catch block silently swallows the error",
            node,
        )


def _goto(node, unit: Unit) -> None:
    unit.report(
        "cpp-ast-goto",
        Severity.MEDIUM,
        "goto obscures control flow — prefer structured flow/RAII",
        node,
    )


def _using_namespace_header(node, unit: Unit) -> None:
    if unit.path.suffix in HEADER_EXTENSIONS and any(
        c.type == "namespace" for c in node.children
    ):
        unit.report(
            "cpp-ast-using-namespace-header",
            Severity.MEDIUM,
            "using namespace in a header pollutes every includer",
            node,
        )


def _hardcoded_const(node, unit: Unit) -> None:
    field = "name" if node.type == "preproc_def" else "declarator"
    name_node = node.child_by_field_name(field)
    if name_node is None or name_node.type != "identifier":
        return
    name = unit.text(name_node)
    if _KNOB.search(name):
        unit.report(
            "cpp-ast-hardcoded-const",
            Severity.MEDIUM,
            f"constant {name} — tuning knob, move to config",
            node,
        )


def _god_function(node, unit: Unit) -> None:
    span = line_span(node)
    if span > GOD_FUNCTION_LINES:
        unit.report(
            "cpp-ast-god-func",
            Severity.MEDIUM,
            f"function {function_name(node, unit.src)}() is {span} lines — decompose",
            node,
        )


def _global_init_call(node, unit: Unit) -> None:
    """`T x = f();` at namespace scope, unless the compiler evaluates it.

    Skipped in a file with parse errors: an unexpanded macro there can make a
    local variable look like a namespace-scope one."""
    if unit.tree.has_error:
        return
    value = node.child_by_field_name("value")
    if value is None or not all(a.type in _NAMESPACE_SCOPE for a in ancestors(node)):
        return
    if has_specifier(node.parent, unit.src, "constexpr", "constinit"):
        return
    for n in walk(value):
        if n.type == "lambda_expression":
            return
        path = callee_path(n, unit.src) if n.type == "call_expression" else ()
        if path and not path[-1].endswith("_cast"):
            unit.report(
                "cpp-ast-global-init-call",
                Severity.MEDIUM,
                f"namespace-scope call to {'::'.join(path)}() — static init order "
                "fiasco",
                node,
            )
            return


def _test_no_assert(node, unit: Unit) -> None:
    name = function_name(node, unit.src)
    body = node.child_by_field_name("body")
    if name not in TEST_MACROS or body is None or _ASSERTS.search(unit.text(body)):
        return
    params = declared_function(node).child_by_field_name("parameters")
    unit.report(
        "cpp-ast-test-no-assert",
        Severity.INFO,
        f"{name}{unit.text(params)} asserts nothing — it only proves the code "
        "does not crash",
        node,
    )


# ── project rules ─────────────────────────────────────────────────────────


def _functions(unit: Unit):
    for node in walk(unit.tree):
        body = node.child_by_field_name("body")
        if node.type == "function_definition" and body is not None:
            yield node, function_name(node, unit.src), body


def _duplicates(units: list[Unit]) -> None:
    treepack.report_duplicates(
        "cpp-ast-duplicate-fn",
        (
            (u, node, name, body)
            for u in units
            if not is_test_file(u.rel)
            for node, name, body in _functions(u)
        ),
    )


def _held_locks(body, unit: Unit) -> list[str]:
    """Mutexes named by one-lock guards, in order. A scoped_lock over several
    takes them deadlock-free, so it is not an ordering."""
    locks: list[str] = []
    for n in walk(body):
        if n.type != "declaration":
            continue
        kind = n.child_by_field_name("type")
        if kind is None or name_segments(kind, unit.src)[-1:] == ():
            continue
        if name_segments(kind, unit.src)[-1] not in _GUARDS:
            continue
        # `lock_guard<mutex> g(mu_);` parses as a function declaration
        decl = n.child_by_field_name("declarator")
        args = None
        if decl is not None:
            args = decl.child_by_field_name("parameters") or decl.child_by_field_name(
                "value"
            )
        if args is not None and len(args.named_children) == 1:
            locks.append(unit.text(args.named_children[0]).removeprefix("this->"))
    return locks


def _lock_order(units: list[Unit]) -> None:
    for unit in units:
        treepack.report_lock_order(
            "cpp-ast-lock-order",
            unit,
            (
                (node, name, _held_locks(body, unit))
                for node, name, body in _functions(unit)
            ),
        )


PACK = Pack(
    language="cpp",
    extensions=EXTENSIONS,
    parser=PARSER,
    node_rules={
        "call_expression": (_shell_call, _unsafe_string, _unsafe_cast, _sql_concat),
        "catch_clause": (_empty_catch,),
        "goto_statement": (_goto,),
        "using_declaration": (_using_namespace_header,),
        "preproc_def": (_hardcoded_const,),
        "init_declarator": (_hardcoded_const, _global_init_call),
        "function_definition": (_god_function, _test_no_assert),
    },
    project_rules=(_duplicates, _lock_order),
)


def run(root: Path, files: list[Path]) -> list[Finding]:
    return PACK.run(root, files)


# ── wiring ────────────────────────────────────────────────────────────────


def local_defs(path: Path, text: str) -> list[tuple[str, int]]:
    """Functions with internal linkage: `static`, or in an anonymous namespace.

    Only in source files. Anything else can be called from a translation unit
    outside the project, and a header's `static` helper is for its includers.
    """
    if path.suffix not in UNIT_EXTENSIONS:
        return []
    src = text.encode()
    found: list[tuple[str, int]] = []
    for node in walk(PARSER.parse(src).root_node):
        if node.type != "function_definition" or in_class(node):
            continue
        name = function_path(node, src)
        if len(name) != 1 or name[0].startswith("operator"):
            continue
        local = has_specifier(node, src, "static") or in_anonymous_namespace(node)
        body = node.child_by_field_name("body")
        head_end = body.start_byte if body is not None else node.end_byte
        head = src[node.start_byte : head_end].decode("utf-8", errors="replace")
        if local and name[0] not in TEST_MACROS and not _KEPT.search(head):
            found.append((name[0], node_line(node)))
    return found


def parse_errors(files: list[Path], encoding: str) -> list[tuple[Path, int, str]]:
    return treepack.parse_errors(files, PARSER, EXTENSIONS, encoding)
