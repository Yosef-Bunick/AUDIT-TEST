"""AST-based Rust PhD rules via tree-sitter.

Production code:
  * rs-ast-unsafe — an unsafe block.
  * rs-ast-command — a process launched through a shell (HIGH), from a
    program name built at run time (MEDIUM), or by a fixed name (INFO).
  * rs-ast-panic / rs-ast-unwrap / rs-ast-expect — code paths that abort.
  * rs-ast-empty-err — an `Err` arm or `if let Err` that does nothing.
  * rs-ast-fs-remove — a file removal whose Result is dropped.
  * rs-ast-sql-format — SQL built with `format!` and handed to a query call.
  * rs-ast-lock-order — two functions take the same locks in opposite order.
  * rs-ast-duplicate-fn — the same function body written twice.
  * rs-ast-hardcoded-const, rs-ast-inline-use, rs-ast-god-func — hygiene.
  * rs-ast-blocking-in-async / rs-ast-await-in-loop — also what ``bottle``
    reports as BOTTLE2 / BOTTLE1.

Test code is exempt from all of those; it has one rule of its own:
  * rs-ast-test-no-assert — a `#[test]` that cannot fail on a wrong result.
"""

import re
from pathlib import Path

import tree_sitter as ts
import tree_sitter_rust as tsrust

from audit_code.adapters.rust.source import (
    is_test_file,
    mask_comments,
    lines_in_tests,
)
from audit_code.adapters.rust.uses import use_map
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

PARSER = ts.Parser(ts.Language(tsrust.language()))
EXTENSIONS = frozenset({".rs"})

_KNOB = re.compile(r"^(?:MAX_|MIN_|TIMEOUT|THRESHOLD|LIMIT|COOLDOWN|RETRY|BATCH|POOL)")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "cmd", "powershell", "pwsh"})
_ABORTS = frozenset({"panic", "todo", "unimplemented"})
_SQL = re.compile(
    r'^"\s*(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER)\b.*\{', re.S
)
_QUERY_CALLS = frozenset(
    {
        "query", "query_as", "query_scalar", "query_row", "query_map", "query_one",
        "query_opt", "execute", "execute_batch", "prepare", "sql_query", "raw_sql",
        "batch_execute", "simple_query",
    }
)  # fmt: skip
# Calls that block the OS thread, by full path prefix.
_BLOCKING = (
    ("std", "thread", "sleep"),
    ("std", "fs"),
    ("std", "net", "TcpStream", "connect"),
    ("std", "net", "UdpSocket", "bind"),
    ("std", "io", "stdin"),
    ("reqwest", "blocking"),
)
# Closures passed to these run off the async executor.
_OFFLOADS = frozenset({"spawn_blocking", "block_in_place", "spawn", "unblock"})
_ASSERTS = re.compile(
    r"\b(?:\w*assert\w*|panic|unreachable|prop_assume)\s*!"
    r"|\.\s*(?:unwrap|expect|unwrap_err|expect_err)\s*\(|\?"
)
_UNUSED_OK = re.compile(r"(?:allow|expect)\b.*\b(?:dead_code|unused)\b", re.S)
# Attributes that say nothing about who calls the item.
_PLAIN_ATTRS = frozenset(
    {
        "inline", "cold", "must_use", "allow", "warn", "deny", "forbid", "expect",
        "doc",
        "cfg", "deprecated", "target_feature", "track_caller", "instrument",
        "optimize", "rustfmt", "clippy",
    }
)  # fmt: skip


# ── reading the tree ──────────────────────────────────────────────────────


def attributes(node, src: bytes) -> list[str]:
    """The text of each attribute written above *node*, without `#[ ]`."""
    out: list[str] = []
    prev = node.prev_named_sibling
    while prev is not None and prev.type in ("attribute_item", "line_comment"):
        if prev.type == "attribute_item":
            out.append(node_text(prev, src).lstrip("#[ \n").rstrip("] \n"))
        prev = prev.prev_named_sibling
    return out


def is_async(function, src: bytes) -> bool:
    return any(
        c.type == "function_modifiers" and "async" in node_text(c, src).split()
        for c in function.children
    )


def callee_path(call, src: bytes) -> tuple[str, ...]:
    """`a::b::c(...)` as segments, generics dropped; () for a method call."""
    fn = call.child_by_field_name("function")
    if fn is not None and fn.type == "generic_function":
        fn = fn.child_by_field_name("function")
    if fn is None or fn.type not in ("identifier", "scoped_identifier"):
        return ()
    return path_segments(fn, src)


def path_segments(node, src: bytes) -> tuple[str, ...]:
    """Segments of a path node, turbofish and generic arguments dropped."""
    if node.type in ("scoped_identifier", "scoped_type_identifier"):
        path = node.child_by_field_name("path")
        name = node.child_by_field_name("name")
        head = path_segments(path, src) if path is not None else ()
        return head + (node_text(name, src),) if name is not None else head
    if node.type == "generic_type":
        inner = node.child_by_field_name("type")
        return path_segments(inner, src) if inner is not None else ()
    return (node_text(node, src).removeprefix("r#"),)


def method_name(call, src: bytes) -> str | None:
    """`x.name(...)` gives name; None for anything else."""
    fn = call.child_by_field_name("function")
    if fn is not None and fn.type == "generic_function":
        fn = fn.child_by_field_name("function")
    if fn is None or fn.type != "field_expression":
        return None
    field = fn.child_by_field_name("field")
    return node_text(field, src) if field is not None else None


def _full_path(segs: tuple[str, ...], unit: Unit) -> tuple[str, ...]:
    """*segs* with its first name expanded through the file's `use` lines."""
    if not segs:
        return segs
    return unit.facts["uses"].get(segs[0], segs[:1]) + segs[1:]


def _prepare(unit: Unit) -> None:
    text = unit.src.decode("utf-8", errors="replace")
    unit.facts["uses"] = use_map(mask_comments(text))
    unit.facts["all_test"] = is_test_file(unit.rel)
    unit.facts["test_lines"] = lines_in_tests(text)


def _in_test(node, unit: Unit) -> bool:
    return unit.facts["all_test"] or node_line(node) in unit.facts["test_lines"]


def _production(rule):
    """Wrap *rule* so it never judges test code."""

    def checked(node, unit: Unit) -> None:
        if not _in_test(node, unit):
            rule(node, unit)

    return checked


# ── production rules ──────────────────────────────────────────────────────


def _unsafe(node, unit: Unit) -> None:
    unit.report(
        "rs-ast-unsafe",
        Severity.HIGH,
        "unsafe block — bypasses Rust's memory safety guarantees",
        node,
    )


def _command(node, unit: Unit) -> None:
    if callee_path(node, unit.src)[-2:] != ("Command", "new"):
        return
    args = node.child_by_field_name("arguments")
    program = args.named_children[0] if args and args.named_children else None
    if program is None or program.type != "string_literal":
        severity = Severity.MEDIUM
        why = "program name built at run time — validate it before launching"
    else:
        name = unit.text(program).strip('"').replace("\\", "/").rsplit("/", 1)[-1]
        if name.lower().removesuffix(".exe") in _SHELLS:
            severity = Severity.HIGH
            why = f"command run through {name} — injection risk, call it directly"
        else:
            severity = Severity.INFO
            why = f"launches {name} — check that its arguments are trusted"
    unit.report("rs-ast-command", severity, f"Command::new: {why}", node)


def _panic(node, unit: Unit) -> None:
    macro = node.child_by_field_name("macro")
    name = unit.text(macro) if macro is not None else ""
    if name in _ABORTS:
        unit.report(
            "rs-ast-panic",
            Severity.MEDIUM,
            f"{name}!() — aborts the process, prefer Result/Option",
            node,
        )


def _unwrap(node, unit: Unit) -> None:
    name = method_name(node, unit.src)
    if name == "unwrap":
        unit.report(
            "rs-ast-unwrap",
            Severity.MEDIUM,
            ".unwrap() — panics on error, use ? or match instead",
            node,
        )
    elif name == "expect":
        unit.report(
            "rs-ast-expect",
            Severity.INFO,
            ".expect() — panics on error with a message; review if recoverable",
            node,
        )


def _is_err_pattern(pattern, unit: Unit) -> bool:
    if pattern is not None and pattern.type == "match_pattern":
        pattern = pattern.named_children[0] if pattern.named_children else None
    if pattern is None or pattern.type != "tuple_struct_pattern":
        return False
    kind = pattern.child_by_field_name("type")
    return kind is not None and unit.text(kind).rsplit("::", 1)[-1] == "Err"


def _does_nothing(body) -> bool:
    if body is None:
        return False
    return body.type == "unit_expression" or (
        body.type == "block" and not has_code(body)
    )


def _report_empty_err(node, unit: Unit) -> None:
    unit.report(
        "rs-ast-empty-err",
        Severity.MEDIUM,
        "empty error handler — silently discards the Err; at minimum log it",
        node,
    )


def _empty_err_arm(node, unit: Unit) -> None:
    if _is_err_pattern(node.child_by_field_name("pattern"), unit) and _does_nothing(
        node.child_by_field_name("value")
    ):
        _report_empty_err(node, unit)


def _empty_if_let_err(node, unit: Unit) -> None:
    cond = node.child_by_field_name("condition")
    if cond is None or cond.type != "let_condition":
        return
    if _is_err_pattern(cond.child_by_field_name("pattern"), unit) and _does_nothing(
        node.child_by_field_name("consequence")
    ):
        _report_empty_err(node, unit)


def _fs_remove(node, unit: Unit) -> None:
    path = _full_path(callee_path(node, unit.src), unit)
    if path[-1:] not in (("remove_dir_all",), ("remove_file",)):
        return
    if node.parent is not None and node.parent.type == "expression_statement":
        unit.report(
            "rs-ast-fs-remove",
            Severity.HIGH,
            f"{'::'.join(path)}() result discarded — permission errors are "
            "silently ignored, use ? or handle the Err",
            node,
        )


def _sql_format(node, unit: Unit) -> None:
    name = method_name(node, unit.src) or "".join(callee_path(node, unit.src)[-1:])
    args = node.child_by_field_name("arguments")
    if name not in _QUERY_CALLS or args is None:
        return
    for arg in args.named_children:
        if arg.type == "reference_expression":
            arg = arg.child_by_field_name("value") or arg
        if arg.type != "macro_invocation":
            continue
        macro = arg.child_by_field_name("macro")
        body = next((c for c in arg.children if c.type == "token_tree"), None)
        if macro is None or unit.text(macro) != "format" or body is None:
            continue
        template = next((c for c in body.children if c.type == "string_literal"), None)
        if template is not None and _SQL.match(unit.text(template).upper()):
            unit.report(
                "rs-ast-sql-format",
                Severity.HIGH,
                f"SQL built with format! and passed to {name}() — injection "
                "risk, bind the values as parameters",
                node,
            )


def _hardcoded_const(node, unit: Unit) -> None:
    name_node = node.child_by_field_name("name")
    name = unit.text(name_node) if name_node is not None else ""
    if _KNOB.search(name):
        unit.report(
            "rs-ast-hardcoded-const",
            Severity.MEDIUM,
            f"const {name} — tuning knob hardcoded, move to config",
            node,
        )


def _inline_use(node, unit: Unit) -> None:
    if any(a.type in ("function_item", "closure_expression") for a in ancestors(node)):
        unit.report(
            "rs-ast-inline-use",
            Severity.INFO,
            "use inside function — hoist to module level",
            node,
        )


def function_name(node, src: bytes) -> str:
    name = node.child_by_field_name("name")
    return node_text(name, src).removeprefix("r#") if name is not None else "?"


def _god_function(node, unit: Unit) -> None:
    span = line_span(node)
    if span > GOD_FUNCTION_LINES:
        unit.report(
            "rs-ast-god-func",
            Severity.MEDIUM,
            f"fn {function_name(node, unit.src)}() is {span} lines — decompose "
            "into smaller functions",
            node,
        )


def _async_context(node, unit: Unit) -> bool:
    """Does *node* run on the async executor?"""
    for a in ancestors(node):
        if a.type == "async_block":
            return True
        if a.type == "function_item":
            return is_async(a, unit.src)
        if a.type == "closure_expression":
            call = a.parent.parent if a.parent is not None else None
            if call is not None and call.type == "call_expression":
                name = method_name(call, unit.src)
                name = name or "".join(callee_path(call, unit.src)[-1:])
                if name in _OFFLOADS:
                    return False
    return False


def _blocking_in_async(node, unit: Unit) -> None:
    path = _full_path(callee_path(node, unit.src), unit)
    if not any(path[: len(p)] == p and len(path) >= len(p) for p in _BLOCKING):
        return
    if node.parent is not None and node.parent.type == "await_expression":
        return
    if _async_context(node, unit):
        unit.report(
            "rs-ast-blocking-in-async",
            Severity.HIGH,
            f"{'::'.join(path)} blocks the executor thread inside async code — "
            "use the async equivalent or spawn_blocking",
            node,
        )


def _await_in_loop(node, unit: Unit) -> None:
    """Only `for`: a `while let` over a channel or stream has to wait in turn."""
    inside = node
    for a in ancestors(node):
        if a.type in ("function_item", "closure_expression", "async_block"):
            return
        if a.type == "for_expression":
            if a.child_by_field_name("body") == inside:
                unit.report(
                    "rs-ast-await-in-loop",
                    Severity.MEDIUM,
                    ".await inside a for loop runs one item after another — if "
                    "they are independent, use join_all or a JoinSet",
                    node,
                )
            return
        inside = a


# ── test rule ─────────────────────────────────────────────────────────────


def _asserting_helpers(unit: Unit) -> set[str]:
    """Functions of this file that assert, directly or through each other."""
    if "asserting" not in unit.facts:
        bodies = {
            function_name(n, unit.src): unit.text(n.child_by_field_name("body"))
            for n in walk(unit.tree)
            if n.type == "function_item" and n.child_by_field_name("body") is not None
        }
        known = {name for name, body in bodies.items() if _ASSERTS.search(body)}
        while True:
            more = {
                name
                for name, body in bodies.items()
                if name not in known and _calls_any(body, known)
            }
            if not more:
                break
            known |= more
        unit.facts["asserting"] = known
    return unit.facts["asserting"]


# Macros that cannot fail a test. Any other macro might assert inside.
_QUIET_MACROS = frozenset(
    {
        "print", "println", "eprint", "eprintln", "dbg", "format", "format_args",
        "vec", "write", "writeln", "matches", "concat", "stringify", "line",
        "file", "include_str", "include_bytes", "env", "thread_local",
    }
)  # fmt: skip


def _calls_any(body: str, names: set[str]) -> bool:
    return any(m in names for m in re.findall(r"\b(\w+)\s*\(", body))


def _test_no_assert(node, unit: Unit) -> None:
    attrs = attributes(node, unit.src)
    heads = {re.split(r"[(\s]", a, maxsplit=1)[0].rsplit("::", 1)[-1] for a in attrs}
    if "test" not in heads or heads & {"should_panic", "ignore"}:
        return
    if node.child_by_field_name("return_type") is not None:
        return  # an Err fails the test
    name = function_name(node, unit.src)
    body = unit.text(node.child_by_field_name("body"))
    if name in _asserting_helpers(unit) or re.search(
        r"\b\w*(?:assert|check|verify|expect)\w*\s*[!(]", body
    ):
        return
    if any(m not in _QUIET_MACROS for m in re.findall(r"\b(\w+)\s*!\s*[(\[{]", body)):
        return
    unit.report(
        "rs-ast-test-no-assert",
        Severity.INFO,
        f"{name}() asserts nothing — it only proves the code does not panic",
        node,
    )


# ── project rules ─────────────────────────────────────────────────────────


def _in_trait_impl(node) -> bool:
    return any(
        a.type == "impl_item" and a.child_by_field_name("trait") is not None
        for a in ancestors(node)
    )


def _production_functions(unit: Unit):
    for node in walk(unit.tree):
        body = node.child_by_field_name("body")
        if node.type == "function_item" and body is not None:
            if not _in_test(node, unit):
                yield node, function_name(node, unit.src), body


def _duplicates(units: list[Unit]) -> None:
    treepack.report_duplicates(
        "rs-ast-duplicate-fn",
        (
            (u, node, name, body)
            for u in units
            for node, name, body in _production_functions(u)
            # `next` for Iter and for IterMut: the language asks for both
            if not _in_trait_impl(node)
        ),
    )


def _held_locks(body, unit: Unit) -> list[str]:
    """Receivers of `let guard = x.lock()`, in order. A lock taken without a
    `let` is released at the end of the statement, so it cannot nest."""
    locks: list[str] = []
    for n in walk(body):
        if n.type != "call_expression" or method_name(n, unit.src) != "lock":
            continue
        if any(a.type == "let_declaration" for a in _statement_path(n)):
            receiver = n.child_by_field_name("function").child_by_field_name("value")
            locks.append(unit.text(receiver).removeprefix("self."))
    return locks


def _statement_path(node):
    for a in ancestors(node):
        if a.type in ("block", "closure_expression", "expression_statement"):
            return
        yield a


def _lock_order(units: list[Unit]) -> None:
    for unit in units:
        treepack.report_lock_order(
            "rs-ast-lock-order",
            unit,
            (
                (node, name, _held_locks(body, unit))
                for node, name, body in _production_functions(unit)
            ),
        )


PACK = Pack(
    language="rust",
    extensions=EXTENSIONS,
    parser=PARSER,
    prepare=_prepare,
    node_rules={
        "unsafe_block": (_production(_unsafe),),
        "macro_invocation": (_production(_panic),),
        "match_arm": (_production(_empty_err_arm),),
        "if_expression": (_production(_empty_if_let_err),),
        "const_item": (_production(_hardcoded_const),),
        "use_declaration": (_production(_inline_use),),
        "function_item": (_production(_god_function), _test_no_assert),
        "await_expression": (_production(_await_in_loop),),
        "call_expression": tuple(
            _production(r)
            for r in (_command, _unwrap, _fs_remove, _sql_format, _blocking_in_async)
        ),
    },
    project_rules=(_duplicates, _lock_order),
)

# The bottleneck command's view of the two async rules.
BOTTLENECK_RULES = {
    "rs-ast-blocking-in-async": "BOTTLE2",
    "rs-ast-await-in-loop": "BOTTLE1",
}


def run(root: Path, files: list[Path]) -> list[Finding]:
    return PACK.run(root, files)


# ── wiring ────────────────────────────────────────────────────────────────


def _reached_from_outside(node, src: bytes) -> bool:
    """Public, called through a trait or FFI, or handled by an attribute."""
    for child in node.children:
        if child.type == "visibility_modifier" and node_text(child, src) == "pub":
            return True
        if child.type == "function_modifiers" and "extern" in node_text(child, src):
            return True
    for a in ancestors(node):
        if a.type in ("trait_item", "macro_definition", "foreign_mod_item"):
            return True
    if _in_trait_impl(node) or _marked_unused(node, src):
        return True
    return any(
        re.split(r"[(\s=:]", attr, maxsplit=1)[0] not in _PLAIN_ATTRS
        for attr in attributes(node, src)
    )


def _marked_unused(node, src: bytes) -> bool:
    """`#[allow(dead_code)]` on the item or on anything around it."""
    return any(
        _UNUSED_OK.match(attr)
        for item in (node, *ancestors(node))
        if item.type in ("function_item", "mod_item", "impl_item")
        for attr in attributes(item, src)
    )


def local_defs(_path: Path, text: str) -> list[tuple[str, int]]:
    """Functions only this crate can call: the ones dead-code can judge."""
    src = text.encode()
    return [
        (function_name(n, src), node_line(n))
        for n in walk(PARSER.parse(src).root_node)
        if n.type == "function_item" and not _reached_from_outside(n, src)
    ]


def parse_errors(files: list[Path], encoding: str) -> list[tuple[Path, int, str]]:
    return treepack.parse_errors(files, PARSER, EXTENSIONS, encoding)
