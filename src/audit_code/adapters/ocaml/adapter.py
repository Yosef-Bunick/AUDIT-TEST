"""OCaml adapter — `dune build @check` is the real syntax+type gate for a dune
project. Without dune (or without a dune-project, where module resolution
cannot work) the files are still parsed with the tree-sitter grammar: syntax
errors FAIL, but a clean parse stays a SKIP — types were never checked."""

import re
from pathlib import Path

from audit_code.adapters.base import LanguageAdapter, rel, run_tool, which
from audit_code.core.audit_shared import configured_encoding
from audit_code.core.models import Severity

# dune/ocaml diagnostics:
#   File "bin/main.ml", line 3, characters 8-9:
#   3 | let x = y
#               ^
#   Error: Unbound value y
#   Error (warning 32 [unused-value-declaration]): unused value z.
_LOC = re.compile(r'^File "(?P<file>[^"]+)", line (?P<line>\d+)')
# `Error (warning N ...)` / `Error (alert ...)`: a warning the dev profile
# promotes to an error. The code type-checks; only the profile's strictness
# rejects it, so it is reported below a real compile error.
# Lines that end a wrapped error message: dune's "-> required by" trail,
# hints, the cram-style exit code, and progress/status lines.
_MSG_END = re.compile(r"^(?:->|Hint:|\[\d+\]|Warning|Done:|Leaving directory)")
_MAX_MSG = 300
_ERR = re.compile(r"^Error(?P<promoted> \([^)]*\))?:\s*(?P<msg>.*)$")


def parse_dune_errors(
    output: str,
) -> list[tuple[str | None, int | None, str, bool]]:
    """(file, line, message, promoted_warning) for every `Error` in dune
    output, attributed to the most recent `File ..., line N` header."""
    errors: list[tuple[str | None, int | None, str, bool]] = []
    file: str | None = None
    line: int | None = None
    open_msg = False  # the last error's message may wrap onto following lines
    for raw in output.splitlines():
        text = raw.strip()
        loc = _LOC.match(text)
        if loc:
            file, line = loc.group("file"), int(loc.group("line"))
            open_msg = False
            continue
        err = _ERR.match(text)
        if err:
            errors.append(
                (file, line, err.group("msg") or text, bool(err.group("promoted")))
            )
            file = line = None
            open_msg = True
            continue
        if open_msg and text and not _MSG_END.match(text):
            f, ln, msg, promoted = errors[-1]
            if len(msg) < _MAX_MSG:
                errors[-1] = (f, ln, f"{msg} {text}", promoted)
        else:
            open_msg = False
    return errors


class OCamlAdapter(LanguageAdapter):
    """Language adapter for OCaml (dune) projects."""

    language = "ocaml"
    extensions = (".ml", ".mli")
    marker_files = ("dune-project",)
    tool_hint = "install OCaml and dune via opam (opam install dune)"

    @classmethod
    def check_files(cls, root: Path, files: list):
        dune = which("dune")
        if not dune:
            return cls._parse_only(
                root, files, "dune not found — types not checked", tool_missing=True
            )
        if not (root / "dune-project").exists():
            return cls._parse_only(
                root,
                files,
                f"{len(files)} OCaml file(s) but no dune-project — types not "
                "checked (module resolution needs a dune build)",
            )

        rc, out, err = run_tool([dune, "build", "@check", "--root", "."], root)
        if rc == -1:
            return cls.skip("dune build timed out")
        if rc == -2:
            return cls.skip(f"dune failed to launch: {err}", True)

        findings = [
            cls.finding(
                msg,
                file=file,
                line=line,
                severity=Severity.MEDIUM if promoted else Severity.HIGH,
            )
            for file, line, msg, promoted in parse_dune_errors(out + "\n" + err)
        ]
        if rc != 0 and not findings:
            # dune failed but we could not parse why — fail closed
            tail = "\n".join((out + err).strip().splitlines()[-5:])
            findings.append(cls.finding(f"dune build failed (rc={rc}): {tail}"))
        notes = [f"{len(files)} OCaml file(s) checked via dune build @check"]
        return cls.result(findings, notes)

    @classmethod
    def _parse_only(cls, root: Path, files: list, reason: str, tool_missing=False):
        """Toolchain-free fallback: parse errors FAIL; a clean parse is a SKIP."""
        try:
            from audit_code.adapters.ocaml.phd import parse_errors
        except ModuleNotFoundError:
            return cls.skip(reason, tool_missing)
        errors = parse_errors([Path(f) for f in files], configured_encoding(Path(root)))
        if not errors:
            return cls.skip(
                f"{reason}; all {len(files)} file(s) parse (tree-sitter)",
                tool_missing,
            )
        findings = [
            cls.finding(f"{msg} (tree-sitter parse)", file=rel(p, root), line=line)
            for p, line, msg in errors
        ]
        return cls.result(findings, [f"{reason}; parse-only check"])

    @staticmethod
    def test_command(target_root: Path) -> list | None:
        dune = which("dune")
        if dune and (target_root / "dune-project").exists():
            return [dune, "test", "--root", "."]
        return None
