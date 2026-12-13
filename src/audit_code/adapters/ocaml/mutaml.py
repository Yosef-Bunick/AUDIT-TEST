"""Mutation testing for OCaml through Mutaml (github.com/jmid/mutaml).

Mutaml mutates inside the compiler: the project opts in with
``(instrumentation (backend mutaml))`` on a library stanza, builds once with
``dune build --instrument-with mutaml``, and ``mutaml-runner`` re-runs the
test executables with one mutant switched on at a time. Its
``mutaml-report.json`` is a list of ``{status, mutant: {number, repl, loc}}``
where status is the test command's exit code: 0 = the tests passed (the
mutant SURVIVED), 124 = timeout, anything else = killed.

Used by the ``ocaml-mutation`` integration (whole project) and by the gate's
G4 (results filtered to the changed lines).
"""

import json
import os
import shutil
from pathlib import Path

from audit_code.adapters.ocaml.dune_files import (
    dune_files,
    strip_comments,
    test_executables,
)

REPORT = "mutaml-report.json"
# mutaml-runner shells out to Unix tools (`timeout`, `/dev/null`): verified
# live, it cannot run under native Windows even with dune and Mutaml installed.
_UNIX = os.name != "nt"


def opted_in(root: Path) -> bool:
    """Does any dune stanza instrument with the mutaml backend?"""
    return any(
        "(backend mutaml"
        in " ".join(
            strip_comments(p.read_text(encoding="utf-8", errors="replace")).split()
        )
        for p in dune_files(root)
    )


def available(root: Path) -> str:
    """'' when Mutaml can run here, else the reason it cannot."""
    if not _UNIX:
        return "Mutaml's runner needs a Unix shell — run under WSL, Linux or macOS"
    if not shutil.which("dune"):
        return "dune not installed"
    if not shutil.which("mutaml-runner"):
        return "Mutaml not installed (opam install mutaml)"
    if not (root / "dune-project").exists():
        return "no dune-project"
    if not opted_in(root):
        return "no dune stanza has (instrumentation (backend mutaml))"
    return ""


def parse_report(text: str) -> list[tuple[str, int, str, bool]]:
    """``(file, line, replacement, killed)`` per mutant in mutaml-report.json."""
    out = []
    for res in json.loads(text):
        mutant = res.get("mutant") or {}
        start = (mutant.get("loc") or {}).get("loc_start") or {}
        rel = str(start.get("pos_fname", "?")).replace("\\", "/")
        for prefix in ("./", "_build/default/"):
            rel = rel.removeprefix(prefix)
        out.append(
            (
                rel,
                int(start.get("pos_lnum", 1)),
                mutant.get("repl") or "(removed)",
                res.get("status") != 0,
            )
        )
    return out


def run(root: Path, run_cmd) -> tuple[list | None, str]:
    """Build instrumented, run every test executable per mutant, parse.

    *run_cmd(cmd, cwd)* → ``(rc, output)``. Returns ``(results, "")`` or
    ``(None, reason)``.
    """
    why = available(root)
    if why:
        return None, why
    exes = test_executables(root)
    if not exes:
        return None, "no (test) stanza to run the mutants against"
    dirs = sorted({str(Path(e).parent.relative_to("_build/default")) for e in exes})
    rc, _out = run_cmd(
        ["dune", "build", "--root", ".", "--instrument-with", "mutaml", *dirs], root
    )
    if rc != 0:
        return None, f"instrumented build failed (exit {rc})"
    report = root / REPORT
    report.unlink(missing_ok=True)
    rc, _out = run_cmd(["mutaml-runner", " && ".join(exes)], root)
    if not report.exists():
        return None, f"mutaml-runner wrote no report (exit {rc})"
    return parse_report(report.read_text(encoding="utf-8", errors="replace")), ""
