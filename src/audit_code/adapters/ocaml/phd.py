"""AST-based OCaml PhD rules via tree-sitter.

Structural checks the portable regex rules cannot make:

  * ml-ast-unhandled-raise — a raising lookup/parse (`Hashtbl.find`,
    `int_of_string`, ...) applied with no enclosing `try` and no
    `exception` case on the surrounding `match`.
  * ml-ast-swallowed-exn — a catch-all exception handler (`| _ -> ()` in a
    `try`, or `| exception _ -> ()`) that silently discards the error, in
    any case position.
  * ml-ast-physical-eq-literal — `==` / `!=` against a string, float, list,
    array, record or tuple literal: physical equality on a fresh allocation
    is (almost) never true.
  * ml-ast-god-func — a function binding over 120 lines.

Only `.ml` files are parsed; interfaces carry no code.
"""

import re
from pathlib import Path

import tree_sitter as ts
import tree_sitter_ocaml as tsocaml
from tree_sitter import Language

from audit_code.adapters.base import rel
from audit_code.audit_shared import configured_encoding
from audit_code.models import Finding, Severity

_PARSER = ts.Parser(Language(tsocaml.language_ocaml()))

# Raising function → its non-raising variant.
_RAISING = {
    "Hashtbl.find": "Hashtbl.find_opt",
    "List.find": "List.find_opt",
    "List.assoc": "List.assoc_opt",
    "List.assq": "List.assq_opt",
    "Sys.getenv": "Sys.getenv_opt",
    "String.index": "String.index_opt",
    "String.rindex": "String.rindex_opt",
    "String.index_from": "String.index_from_opt",
    "String.rindex_from": "String.rindex_from_opt",
    "int_of_string": "int_of_string_opt",
    "float_of_string": "float_of_string_opt",
    "bool_of_string": "bool_of_string_opt",
}
# Literal node types that always denote a fresh (boxed) allocation.
_BOXED_LITERALS = frozenset(
    {
        "string",
        "quoted_string",
        "list_expression",
        "array_expression",
        "record_expression",
        "tuple_expression",
    }
)
_FUNC_BODIES = frozenset({"fun_expression", "function_expression"})
# Jane Street's Base/Core shadow List/String/Hashtbl/Option with total
# (option-returning) versions, so module-qualified lookups there do not raise.
STDLIB_SHADOWED = re.compile(r"\bopen!?\s+(?:Base|Core|Core_kernel)\b")
_GOD_FUNC_LINES = 120


def _text(node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.children))


def _field_of(node) -> str | None:
    """The field name *node* occupies in its parent, if any."""
    parent = node.parent
    if parent is None:
        return None
    for i, child in enumerate(parent.children):
        if child.id == node.id:
            return parent.field_name_for_child(i)
    return None


def _is_catch_all(pattern) -> bool:
    return pattern is not None and pattern.type == "any_pattern"


def _has_exception_case(match_node) -> bool:
    for case in match_node.children:
        if case.type != "match_case":
            continue
        pat = case.child_by_field_name("pattern")
        if pat is not None and pat.type == "exception_pattern":
            return True
    return False


def _is_handled(node) -> bool:
    """True when an enclosing `try` body or a `match` scrutinee with an
    `exception` case would see an exception raised at *node*."""
    child = node
    parent = node.parent
    while parent is not None:
        if _field_of(child) == "expression":
            if parent.type == "try_expression":
                return True
            if parent.type == "match_expression" and _has_exception_case(parent):
                return True
        child, parent = parent, parent.parent
    return False


def _finding(rule_id, severity, message, path, root, node) -> Finding:
    return Finding(
        rule_id=rule_id,
        severity=severity,
        message=message,
        file=rel(path, root),
        line=node.start_point[0] + 1,
        language="ocaml",
        source="ast-phd",
    )


def _check_unhandled_raise(node, src, path, root, out, ctx) -> None:
    if node.type != "application_expression":
        return
    fn = node.child_by_field_name("function")
    if fn is None or fn.type != "value_path":
        return
    name = _text(fn, src).replace(" ", "")
    safe = _RAISING.get(name)
    if safe is None or (ctx["shadowed"] and "." in name) or _is_handled(node):
        return
    out.append(
        _finding(
            "ml-ast-unhandled-raise",
            Severity.MEDIUM,
            f"{name} raises on a missing/invalid value and nothing here handles "
            f"it — use {safe} or catch the exception",
            path,
            root,
            node,
        )
    )


def _check_swallowed_exn(node, src, path, root, out, ctx) -> None:
    if node.type != "match_case":
        return
    body = node.child_by_field_name("body")
    if body is None or body.type != "unit":
        return
    pat = node.child_by_field_name("pattern")
    parent = node.parent
    in_try = parent is not None and parent.type == "try_expression"
    catch_all = (in_try and _is_catch_all(pat)) or (
        pat is not None
        and pat.type == "exception_pattern"
        and _is_catch_all(pat.child_by_field_name("pattern"))
    )
    if catch_all:
        out.append(
            _finding(
                "ml-ast-swallowed-exn",
                Severity.MEDIUM,
                "catch-all handler returns () — every exception, including "
                "Out_of_memory and Stack_overflow, is silently discarded",
                path,
                root,
                node,
            )
        )


def _is_boxed_literal(node, src) -> bool:
    if node is None:
        return False
    if node.type == "parenthesized_expression":
        inner = [c for c in node.children if c.is_named]
        return len(inner) == 1 and _is_boxed_literal(inner[0], src)
    if node.type == "number":
        text = _text(node, src).lower()
        return not text.startswith("0x") and any(c in text for c in ".e")
    if node.type in _BOXED_LITERALS:
        return _text(node, src).replace(" ", "") not in ("[]", "[||]")
    return False


def _check_physical_eq(node, src, path, root, out, ctx) -> None:
    if node.type != "infix_expression":
        return
    op = node.child_by_field_name("operator")
    if op is None or _text(op, src) not in ("==", "!="):
        return
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if _is_boxed_literal(left, src) or _is_boxed_literal(right, src):
        out.append(
            _finding(
                "ml-ast-physical-eq-literal",
                Severity.MEDIUM,
                f"physical equality ({_text(op, src)}) against a literal compares "
                "addresses, not contents — use = / <> (or String.equal)",
                path,
                root,
                node,
            )
        )


def _is_function_binding(node) -> bool:
    if any(c.type == "parameter" for c in node.children):
        return True
    body = node.child_by_field_name("body")
    return body is not None and body.type in _FUNC_BODIES


def _check_god_function(node, src, path, root, out, ctx) -> None:
    if node.type != "let_binding" or not _is_function_binding(node):
        return
    span = node.end_point[0] - node.start_point[0] + 1
    if span <= _GOD_FUNC_LINES:
        return
    pat = node.child_by_field_name("pattern")
    name = _text(pat, src) if pat is not None else "?"
    out.append(
        _finding(
            "ml-ast-god-func",
            Severity.MEDIUM,
            f"let {name} is {span} lines — decompose into smaller functions",
            path,
            root,
            node,
        )
    )


_RULES = (
    _check_unhandled_raise,
    _check_swallowed_exn,
    _check_physical_eq,
    _check_god_function,
)


def run(root: Path, files: list[Path]) -> list[Finding]:
    encoding = configured_encoding(root)
    findings: list[Finding] = []
    for path in files:
        if path.suffix != ".ml":
            continue
        try:
            src = path.read_text(encoding=encoding, errors="replace").encode()
        except OSError:
            continue
        ctx = {"shadowed": STDLIB_SHADOWED.search(src.decode("utf-8", "replace"))}
        tree = _PARSER.parse(src)
        for node in _walk(tree.root_node):
            for rule in _RULES:
                rule(node, src, path, root, findings, ctx)
    return findings
