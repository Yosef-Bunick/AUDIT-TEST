"""opam-deps integration — libraries a project uses but its opam files never declare.

The OCaml side of the ``deps`` scanner: Python's derives ``.requirements``
from imports; OCaml's declarations already live in ``*.opam`` ``depends``, so
this checks them instead. Every library named in a dune ``(libraries ...)``
or ``(pps ...)`` field is mapped to its opam package (the part before the
first ``.``: ``lwt.unix`` → ``lwt``) and must appear in some ``*.opam``
``depends`` / ``depopts`` — otherwise ``opam install --deps-only`` gives a
build that fails on a clean machine. MEDIUM when the stanza ships (it has a
``public_name`` / ``package`` field, or is a test, which ``opam install -t``
runs); INFO when it is dev-only (benchmarks, examples), which opam never builds.

Not flagged: libraries the project defines itself (``name`` / ``public_name``
of its own ``library`` stanzas), the compiler's own libraries, and anything in
a project with no ``*.opam`` file (nothing to check against → SKIP).
"""

import re
from pathlib import Path

from audit_code.adapters.ocaml.dune_files import dune_files, stanzas, strip_comments
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import AuditResult, AuditStatus, Finding, Severity

AUDIT_ID = "opam-deps"
# Shipped with the compiler — never an opam dependency.
_COMPILER_LIBS = {
    "stdlib", "unix", "str", "threads", "dynlink", "bigarray",
    "compiler-libs", "runtime_events", "ocamldoc", "raw_spacetime", "camlinternalFormat",
}  # fmt: skip
_FIELD = re.compile(r"\((libraries|pps)\b")
_ATOM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
_OWN = re.compile(r"\((?:name|public_name|names|public_names)\s+([^()]+)\)")
_DEPENDS = re.compile(r"\b(?:depends|depopts)\s*:\s*\[(.*?)\]", re.S)
_PKG = re.compile(r'"([A-Za-z0-9_+.-]+)"')


def _field_body(text: str, start: int) -> str:
    """Text inside the parenthesised field that opens at *start*."""
    depth, i = 0, start
    while i < len(text):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1 : i]
        i += 1
    return text[start + 1 :]


def _ships(stanza: str) -> bool:
    head = stanza[1:].split(None, 1)[0] if len(stanza) > 1 else ""
    return head in ("test", "tests") or bool(
        re.search(r"\((?:public_names?|package)\s", stanza)
    )


def _uses(text: str) -> set[str]:
    """Library names in every (libraries …) / (pps …) field of a dune file."""
    names: set[str] = set()
    for m in _FIELD.finditer(text):
        body = _field_body(text, m.start())
        body = body.split(None, 1)[1] if len(body.split(None, 1)) > 1 else ""
        # (select out from (a -> x) (-> y)) and (re_export x): keep the libraries
        body = re.sub(r"\bselect\s+\S+\s+from\b", " ", body)
        body = re.sub(r"->\s*[\w.-]+", " ", body)
        for atom in _ATOM.findall(body.replace("re_export", " ")):
            if not atom.startswith("-"):
                names.add(atom)
    return names


def scan(root: Path):
    """``(used, own, declared, opam_files)`` for the project at *root*."""
    enc = configured_encoding(root)
    used: dict[str, tuple[str, bool]] = {}  # package -> (dune file, ships?)
    own: set[str] = set()
    for path in dune_files(root):
        text = strip_comments(path.read_text(encoding=enc, errors="replace"))
        for m in _OWN.finditer(text):
            own.update(n.split(".")[0] for n in m.group(1).split())
        rel = path.relative_to(root).as_posix()
        for stanza in stanzas(text):
            ships = _ships(stanza)
            for lib in sorted(_uses(stanza)):
                pkg = lib.split(".")[0]
                if pkg not in used or (ships and not used[pkg][1]):
                    used[pkg] = (rel, ships)
    opams = sorted(p for p in root.glob("*.opam"))
    declared = {p.stem for p in opams}
    for p in opams:
        for block in _DEPENDS.findall(p.read_text(encoding=enc, errors="replace")):
            declared.update(_PKG.findall(block))
    return used, own, declared, opams


def run(target_root, timeout=60):
    root = Path(target_root)
    used, own, declared, opams = scan(root)
    if not opams:
        return AuditResult(
            audit_id=AUDIT_ID,
            status=AuditStatus.SKIP,
            stdout="SKIP: no *.opam file to check dune libraries against",
        )
    missing = {
        pkg: where
        for pkg, where in sorted(used.items())
        if pkg not in declared and pkg not in own and pkg not in _COMPILER_LIBS
    }
    findings = [
        Finding(
            rule_id="opam-undeclared-dep",
            severity=Severity.MEDIUM if ships else Severity.INFO,
            message=(
                f"library `{pkg}` is used but no *.opam declares it in depends"
                + ("" if ships else " (dev-only stanza: opam never builds it)")
            ),
            file=where,
            line=1,
            language="ocaml",
            source=AUDIT_ID,
        )
        for pkg, (where, ships) in missing.items()
    ]
    return AuditResult(
        audit_id=AUDIT_ID,
        status=(
            AuditStatus.WARN
            if any(f.severity == Severity.MEDIUM for f in findings)
            else AuditStatus.PASS
        ),
        findings=findings,
        stdout=(
            f"{len(findings)} undeclared opam dependenc(ies)"
            f" ({sum(f.severity == Severity.MEDIUM for f in findings)} in shipped code)"
            if findings
            else f"all {len(used)} used libraries declared or project-local"
        ),
    )
