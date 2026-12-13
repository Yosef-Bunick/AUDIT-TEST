"""OCaml's external tools, run as audit modules when OCaml is detected."""

from audit_code.adapters._language import Tool
from audit_code.adapters.ocaml.tools import (
    ocaml_coverage,
    ocamlformat,
    opam_deps,
    opam_osv,
)

TOOLS = (
    Tool("ocamlformat", "ocamlformat (dune @fmt)", ocamlformat),
    Tool("opam-osv", "opam dependency CVE scan (OSV)", opam_osv),
    Tool("opam-deps", "dune libraries missing from *.opam depends", opam_deps),
    Tool("ocaml-coverage", "OCaml functions never run (bisect_ppx)", ocaml_coverage),
)
