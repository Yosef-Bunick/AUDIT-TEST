# Integrations — Reference

Lightweight wrappers around external tools. Every check degrades to a SKIP when its tool is absent — never a fake pass.

---

## python-syntax
`ast.parse()` on every `.py` file. Built-in, always available. No tool install needed.

The AST parser catches parse errors only — not import errors, not type errors, not runtime bugs. It's the first gate: if a file won't parse, nothing else can be trusted.

## lint (ruff)
`ruff check .` with rules: `E, F, W, I, B, S`. Same as quality Q2 but run standalone.
SKIP if ruff not installed.

## black (formatting)
`black --check .` — formatting drift check.
In `--fix` mode: `black .` auto-formats.
SKIP if black not installed.

## semgrep
`semgrep scan --config p/python --json --quiet --metrics off` with exclude list: `.venv, venv, node_modules, .git, __pycache__, dist, build`.

Structural pattern matching — catches patterns AST-walkers miss (e.g. specific library misuse, framework anti-patterns).

SKIP if semgrep not installed.

## bandit
`bandit -r . -f json -q --severity-level medium` with exclude list: `.venv, venv, node_modules, .git, __pycache__, dist, build, tests`.

Python-specific security scanner. Uses `--severity-level medium` to skip INFO-level noise (subprocess, assert) — expected for an audit tool that IS a subprocess orchestrator.

Excludes `tests/` to avoid JUnit XML parsing false MEDIUMs.

SKIP if bandit not installed.

---

## Native language linters

Auto-detected per-language. Only run when the language is detected in the project. SKIP if the linter tool is not installed.

| Language | Linter | What it runs |
|----------|--------|-------------|
| JavaScript | eslint | `eslint .` |
| JavaScript | prettier | `prettier --check .` |
| Java | checkstyle | Checkstyle XML config |
| Java | pmd | PMD ruleset |
| Go | go-vet | `go vet ./...` |
| Go | golangci-lint | `golangci-lint run` |
| Rust | clippy | `cargo clippy` |
| Rust | rustfmt | `cargo fmt --check` |
| C# | dotnet-format | `dotnet format` |
| C/C++ | clang-tidy | `clang-tidy` per file |
| C/C++ | cppcheck | `cppcheck` per file |
| HTML | htmlhint | `htmlhint` |
| CSS/SCSS | stylelint | `stylelint` |
| SQL | sqlfluff | `sqlfluff parse` (ANSI) |
| PHP | phpstan | `phpstan analyse --no-progress --error-format=raw .` |
| Ruby | rubocop | `rubocop --format progress .` |
| Swift | swiftlint | `swiftlint lint --quiet` |
| Kotlin | detekt | `detekt --input . --report txt` |
| Dart | dart-analyze | `dart analyze .` |
| Scala | scalafix | `scalafix --check` |
| Elixir | credo | `mix credo --format oneline` |
| Zig | zig-fmt | `zig fmt --check .` |
| Lua | luacheck | `luacheck . --no-color` |
| Haskell | hlint | `hlint .` |
| OCaml | ocamlformat | `dune build @fmt` (SKIP without `.ocamlformat`) |

Not a linter, but dispatched the same way for OCaml: **opam-osv** checks every
package pinned in `*.opam.locked` / `dune.lock/*.pkg` against
[OSV](https://osv.dev) (ecosystem `opam`, the OCaml security team's OSEC
advisories) — HIGH per vulnerable pin. One HTTPS request to api.osv.dev; SKIP
without a lockfile, when offline, or with `AUDIT_NO_NETWORK=1`.

**ocaml-coverage** is OCaml's Q5: it runs
`dune runtest --instrument-with bisect_ppx` and flags (MEDIUM) every non-test
function whose instrumented lines all have zero hits — SKIP unless a dune
stanza has `(instrumentation (backend bisect_ppx))` and `bisect-ppx-report` is
installed. **opam-deps** checks that every library used in a dune `(libraries …)`
or `(pps …)` field (mapped to its package: `lwt.unix` → `lwt`) is declared in a
`*.opam` `depends`/`depopts` — MEDIUM in stanzas that ship (`public_name`,
`package`, tests), INFO in dev-only ones; project-local and compiler libraries
are exempt. **ocaml-mutation** is OCaml's Q8 and, like MegaLinter, opt-in only
(`audit-test ocaml-mutation`): it runs [Mutaml](https://github.com/jmid/mutaml)
— one build with `--instrument-with mutaml`, then `mutaml-runner` over every
`(test)` executable — reads `mutaml-report.json` and reports each mutant the
tests did not catch as INFO. SKIP without `mutaml-runner` or a stanza with
`(instrumentation (backend mutaml))`, and on native Windows: Mutaml's runner
shells out to Unix tools (`timeout`, `/dev/null`), so run it under WSL, Linux
or macOS. Mutaml mutates a random 50% of sites by default; set `-mut-rate 100`
in the stanza for a deterministic, complete run. Neither
opt-in module is switched on by `--skip`.

24 native linters across 18 languages. The first 13 rows have dedicated CLI
flags (`--eslint`, `--clippy`, …); the newer eleven (phpstan → ocamlformat) have **no
dedicated flag** — they auto-dispatch whenever their language is detected,
and SKIP cleanly when the tool isn't installed.

Language detection: marker files at project root OR any source file with the language's extension. Detection is gated on actual files present — `audit-test -s quality` won't fire clippy on a Python-only repo just because cargo happens to be installed on the box.

---

## MegaLinter (opt-in)

`audit-test megalinter` / `--megalinter`. Runs the [MegaLinter](https://megalinter.io)
umbrella scanner via `mega-linter-runner` (the official npm wrapper) or a bare
`megalinter` binary, whichever is on PATH — flat text output, no reports
directory.

Thorough but slow, so it **never runs by default** — it's excluded from
`audit-test`, `full`, and `min`; you must name it. SKIP if neither runner is
installed.
