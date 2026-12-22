# Changelog

## Unreleased

### Install (read before upgrading)
- Dependencies are now per language: `pip install "audit-test[python]"`,
  `[rust]`, `[cpp]`, ... or `[all]`. Plain `pip install audit-test` no longer
  brings the Python linters or any tree-sitter grammar.
- Every command names the missing extra and the line that installs it. A
  partial check that found nothing is a SKIP, not a PASS.

### Added
- `gate` for Rust and C/C++: syntax, new findings, test suite (`cargo test` /
  CMake + `ctest`), execution of the changed lines (`cargo llvm-cov` / gcov)
  and built-in mutation testing.
- `callgraph`, `--from-traceback` (Rust panics; AddressSanitizer, gdb and
  Valgrind stacks), `profile` and `compare` for Rust and C/C++; `bottle` for
  Rust.
- `cargo-osv` (advisory scan of `Cargo.lock`), `rust-coverage` and
  `cpp-coverage` audit steps.
- Dead-code check for C/C++ functions with internal linkage.
- Rules for SQL built from strings, inconsistent lock order, duplicate
  function bodies and tests that assert nothing (Rust, C/C++); `.await` in a
  loop (Rust).

### Changed
- `bottle --json` has language-neutral `test_timing` / `test_timing_note`
  keys; the `ocaml_*` names stay as aliases.
- `poly-rust-async-blocking` is now `rs-ast-blocking-in-async`.
- `rs-ast-module-side-effect` is gone: Rust has no import-time code, so it
  could only misfire.
- The OCaml gate, coverage and OSV scan share their logic with the new ones
  (`engines/lang_gate.py`, `engines/line_coverage.py`, `core/osv.py`).

### Fixed
- Rust and C/C++ rules matched text inside comments and strings.
- Rust: test functions were called dead and generic ones never checked;
  `None => {}` counted as a swallowed error while `Err(_) => ()` did not;
  `use crate::…` / `super::…` did not resolve in `graph`; `src/bin/` and
  `src/target/` were skipped as build output.
- `gate` always failed G1 on Python projects other than this repository: it
  looked for the audit scripts inside the project.
- `--path gate` (or any folder named like a command) ran that command instead
  of auditing the folder.
- C++: `catch (...) { throw; }` was flagged; headers under `include/` did not
  resolve in `graph`; `.hxx` files were never scanned.

## 1.2.4 (current)

### Added
- `a-`: a short fourth command name, identical to `audit-test`.

### Changed
- `examples/github-actions.yml` installs `audit-test` (the old package name
  did not exist on PyPI).
- Removed leftover repo files (an empty Scalene profile, a finished
  to-do list, an unrelated example config).
- Removed references to other agent tools from the roadmap, docs and code
  comments; dropped two hardcoded names that belonged to one private project
  (`agents.hermes` in the wiring stdout check, `.hermes` in the `deps` skip
  list).

## 1.2.3

### Changed
- PyPI metadata: author, project links, classifiers and keywords; the
  summary counts 22 languages and says which ones get the
  execution-coverage (Python, OCaml) and mutation (Python) gates. License declared as the SPDX expression
  `CC-BY-NC-ND-4.0` (setuptools>=77).

## 1.2.2

### Changed
- Removed the unused `audit_code/init.py` stub (it carried a stale
  `0.3.2` version).
- The self-audit (wiring, phd, quality) is fully clean: 0 HIGH, with
  `black>=26.10.1` installed.

## 1.2.1

### Changed
- README: documents `prune` and the flags it was missing (`gate --kill`,
  `gate --no-static`, `callgraph --guess/--top/--no-text`, `bottle quality`,
  `req`); language and adapter counts include OCaml (22 languages, 20
  adapters).

## 1.2.0

### Changed
- Source reorganised into one folder per language plus shared engines; see
  `docs/architecture.md`. `src/audit_code/` now holds `cli/` (one file per
  command), `core/` (shared helpers), `engines/` (polyglot, runner, gate,
  graph, call graph, profiler, prune), `adapters/<lang>/` (everything for
  one language, including its linters) and `integrations/` (semgrep,
  megalinter). Engines reach languages only through the registry in
  `adapters/_registry.py`.
- The standalone audit scripts moved: `audit_*.py` to
  `src/audit_code/adapters/python/`, `audit_gate.py` and
  `run_all_audits.py` to `src/audit_code/engines/`.
- `python -m audit_code.callgraph` is now
  `python -m audit_code.engines.callgraph`. Commands, flags, tool names and
  `audit-code.toml` settings are unchanged.
- Cross-language graph edges now name every language (`.mjs`, `.kt`,
  `.swift`, `.php`, `.cc`, ... had no name before).

### Added
- `audit-test prune`: which code one command needs for the outputs you
  want (draft; see `docs/prune.md`).

## 0.4.1

### Added
- `tree-sitter-cpp` shipped as a core dependency — the C/C++ deep AST pass
  now works on a plain `pip install audit-test` (previously it always SKIPped
  because the grammar was never installed)

### Docs
- README, `docs/phd.md`, `docs/integrations.md` and `docs/skill.md` brought up
  to v0.4 reality: all 52 phd rule IDs documented (C7–C9, T7, F5, G1–G3,
  SEC4–SEC7, B4–B5, R9–R10 were missing), 23 native linters + MegaLinter
  listed, 21 languages / two-tier polyglot engine described, wiring
  `# audit: ok` support and the `--json`/`--sarif`/`--junit` report flags
  documented
- Fixed stale `__version__` in `audit_code/__init__.py` (0.3.9 → 0.4.1)

## 0.4.0

Cumulative since 0.1.0 — see git history for per-release detail.

### Added
- Polyglot deep coverage: 63→72 tree-sitter AST rules across 9 languages
  (JS/TS, Rust, Go, Java, C#, Kotlin, Swift, PHP, C/C++), 19 syntax adapters,
  10 graph languages with cross-language subprocess/FFI edge detection
- 30 new polyglot regex rules from the external code-review checklists
  (React hooks, loose equality, Go mutex-by-value, Rust async blocking I/O,
  Java String ==, C# sync-over-async, C malloc checks, Kotlin GlobalScope,
  Swift IUO, PHP SQL interpolation) + a CSS/SCSS/LESS language spec
- Python PhD engine grown to 55 rules (new: SEC6 string-built SQL,
  SEC7 DEBUG=True in settings, B5 validation asserts, R10 double basicConfig)
- 23 linter integrations incl. opt-in MegaLinter (`--megalinter`)
- Profiler, surgeon v2 (cross-file port), focus groups, Q5 coverage cache

### Changed
- `quality.py` decomposed: Q0–Q8 sections extracted from the 550-line
  `run()` god function into per-section helpers
- Tarjan SCC replaced the recursion-limit hack in the graph module

## 0.1.0

### Added
- Real language adapters for all 9 supported languages — actual syntax checks
  (`node --check`, `gofmt -e`, `cargo check`, `javac`, `dotnet build`,
  `-fsyntax-only`/`/Zs`, stdlib tag/brace balance, `sqlfluff parse`) with
  honest `SKIP` + install hint when the toolchain is missing (never a fake PASS)
- Adapter results (per-language syntax audits + native test suites for
  non-Python languages) wired into the runner report and exit code
- Language filter from `audit-code.toml` (`[audit] languages`, empty = auto)
- `--profile` flag and `[reporting]` config defaults wired through the CLI
- Adapter contract tests (`tests/test_adapters.py`), including the
  missing-tool-must-SKIP guarantee
- `audit-code` CLI with `--min`, `--full`, `--fix`, `--path`, `--report-only`
- `audit-code gate` — per-change verification against git HEAD
- Five audit modules: wiring, phd, runtime, suite, quality
- `.audit-test-ignore` — user-configurable skip patterns
- `--min-severity=HIGH` flag on phd audit
- Structured result model (`AuditResult`, `Finding`, `Severity`)
- Auto-format via `--fix` (black + ruff)
- Test coverage (phd T1/T2/T3 satisfaction)
- Package config (`audit_config.py`, `src/audit_code/config.py`)
- Shared constants (`audit_shared.py`)
- Ruff lint integration with configurable ignore list
- Standalone script support (copy into any project, run directly)
- pip-installable via `pip install -e .`

### Added
- Verification test suite (41 tests across 5 files): CLI exit codes, config contract,
  SARIF/JUnit output shape, adapter plumbing (run_tool, source walk, TimeBudget),
  and profile wiring — encoding every manual check run after changes
- Q7 regression guard: quality audit against project with `tests/` dir catches
  hygiene-loop crashes invisible to projects without one
- Adapters now respect project `.audit-test-ignore` — `detect()` and `collect_files()`
  load project-local excludes and pass to `iter_source_files()` for walk pruning

### Fixed
- Quality Q7 hygiene loop `NameError` (`py_file` undefined in loop using `p`) —
  triggered only when `tests/` exists in the target project
- Quality `_py_files` now uses `os.walk` with dirname pruning instead of `rglob` —
  eliminates 30s+ timeouts on projects with large non-Python directories
- Quality `EXCLUDE_DIRS` expanded with common project subdirs (bunick-ai-desktop,
  logs, eval_results, golden_tasks, fixes and info, .vscode, .idea)
- Language detection missed source files at the project root (only
  subdirectories were scanned); Python detection stopped at the first
  non-venv directory regardless of match
- Adapter syntax checks returned unconditional PASS without checking anything;
  their results (and `discover()`'s) were computed and discarded
- `UnicodeEncodeError` crash printing ✓/✗ status glyphs on cp1252 Windows consoles
- Python-specific audits (wiring/phd/runtime/suite/quality) now report one
  honest SKIP row on projects with no Python instead of vacuous passes
- Wiring audit: public methods overriding an externally-defined base class
  (e.g. `HTMLParser.handle_starttag`) are no longer flagged as dead symbols
- Duplicated dead block in `quality._tool()`; config loaded but unused in `cli.py`
