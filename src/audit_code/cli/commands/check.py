"""`check` / `fix` - encoding check of the target's files."""

import sys

from audit_code.cli.args import command_index
from audit_code.core import encoding_check
from audit_code.core.audit_shared import normalize_encoding
from audit_code.core.models import EXIT_FAIL, EXIT_PASS
from audit_code.core.project import find_target_root
from audit_code.engines.surgeon import main as surgeon_main


def _handle_fix() -> None:  # audit: ok (CLI entry point)
    """Delegate to surgeon — surgical line-based file edits."""
    idx = command_index("surgeon")
    sys.argv = sys.argv[:idx] + sys.argv[idx + 1 :]  # strip 'surgeon'
    surgeon_main()


def _handle_check() -> None:
    """`check [encoding...] [--path DIR]` — verify every file decodes as encoding.

    Encoding may be several tokens ('GB 18030'); if omitted, the target's
    #encoding (or utf-8) is used.  Path-like args or --path pick the project.
    """
    idx = command_index("check")
    args = sys.argv[idx + 1 :]
    if args and args[0] in ("help", "-h", "--help"):
        print(
            "check — verify every text file decodes under an encoding\n\n"
            "  check                 use the project's #encoding (or utf-8)\n"
            "  check <encoding>      e.g. utf-8 | ascii | UTF-16 | gb18030\n"
            "  check <encoding> --path <dir>   check another project\n\n"
            "Configure a project's expected encoding with a line in "
            ".audit-test-ignore:\n  #encoding utf-8"
        )
        sys.exit(0)

    root: str | None = None
    enc_tokens: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--path", "-p"):
            root = args[i + 1] if i + 1 < len(args) else None
            i += 2
            continue
        if a.startswith("/") or a.startswith("C:") or a.startswith("D:"):
            root = a
            i += 1
            continue
        enc_tokens.append(a)
        i += 1

    encoding = " ".join(enc_tokens) if enc_tokens else None
    if encoding is not None:
        try:
            encoding = normalize_encoding(encoding)
        except LookupError:
            print(
                f"unknown encoding: {' '.join(enc_tokens)!r} — try utf-8, ascii, gb18030"
            )
            sys.exit(2)
    target = find_target_root(root)
    result = encoding_check.run(target, encoding)
    print(result.stdout)
    sys.exit(EXIT_FAIL if result.is_failure else EXIT_PASS)
