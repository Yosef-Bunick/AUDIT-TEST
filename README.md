# 🐇 audit-test

**One command. One policy. One fail-closed verdict.**

Polyglot code auditor — syntax, wiring, PHD static analysis, runtime checks,
test suite health, quality gates, deep tree-sitter AST rules, and 24 native
linters across 22 languages. All in one shot. Zero config needed.

[![Install](https://img.shields.io/badge/%F0%9F%9B%A0%EF%B8%8F-Install-f7a800)](#install)
[![Usage](https://img.shields.io/badge/%F0%9F%93%90-Usage-7dd3a8)](#usage)
[![How It Works](https://img.shields.io/badge/%E2%9A%99%EF%B8%8F-How_It_Works-7ab3ff)](#the-stack)
[![License](https://img.shields.io/badge/%F0%9F%93%9C-CC_BY--NC--ND_4.0-d4d4d4)](#license)


## Install

Install what your project needs, by language:

```powershell
pip install "audit-test[python]"
pip install "audit-test[rust]"
pip install "audit-test[cpp]"           # C and C++
pip install "audit-test[python,rust]"   # several at once
pip install "audit-test[all]"           # every language, plus semgrep
```

| Extra | What it adds |
|---|---|
| `python` | ruff, bandit, mypy, black, coverage, pip-audit, mutmut, pytest-xdist |
| `javascript` (or `typescript`), `rust`, `go`, `java`, `csharp`, `kotlin`, `swift`, `php`, `cpp`, `ocaml` | that language's tree-sitter grammar, which the deep rules, `callgraph`, `profile` and `gate` use |
| `sql` | sqlfluff |
| `all` | all of the above and semgrep |

Plain `pip install audit-test` has no dependencies (one small one on Python 3.10).
It runs the built-in Python audits and the portable rules for every language. When a
project needs an extra you don't have, every command says so and prints the line to
run, and a partial check that found nothing shows as **SKIP**, not as a pass.

That gives you four identical commands: `audit-test`, `audit-code`,
`audit-tests` and the short `a-`:

```powershell
a- v            # same as audit-test v
```

> Non-Python linters (ESLint, Prettier, clippy, go vet, clang-tidy, …) are
> external toolchains pip can't install. audit-test detects them at runtime and
> cleanly **SKIP**s any that are missing — it never fakes a pass.

Or from source:

```powershell
git clone https://github.com/Yosef-Bunick/AUDIT-TEST.git
cd AUDIT-TEST
pip install -e ".[all]"   # or only your languages: ".[python]"
```

### Windows: `audit-test` not recognized

pip installs the console scripts into Python's user *Scripts* directory, which
Windows does not put on `PATH` by default. The package is installed fine — the
shell just can't see the launcher.

**The reliable way — no `PATH` change, works under group policy:**

```powershell
python -m audit_test          # same as `python -m audit_code`
```

Prefer this on managed/corporate machines. AppLocker policies commonly block
running `.exe` files out of `%APPDATA%`, so `audit-test.exe` can fail with
*"This program is blocked by group policy"* even once `PATH` is correct. Going
through `python -m` sidesteps that entirely, because the executable being run
is `python.exe` from its normal allow-listed location.

**Or put the Scripts directory on `PATH`** (persists for your user, and
refreshes the current session — no reboot):

```powershell
$scripts = python -c "import sysconfig; print(sysconfig.get_path('scripts','nt_user'))"
$user = [Environment]::GetEnvironmentVariable('Path','User')
if ($user -notlike "*$scripts*") {
    [Environment]::SetEnvironmentVariable('Path', "$user;$scripts", 'User')
}
$env:Path = "$env:Path;$scripts"
```

Asking Python for the path beats hardcoding one: the directory carries the
interpreter version (`…\Python312\Scripts`), so a pasted literal path breaks on
every other Python. The `-notlike` guard keeps repeat runs from appending
duplicates. If you installed into a virtualenv or system-wide rather than with
`pip install --user`, drop the `'nt_user'` argument — plain
`sysconfig.get_path('scripts')` gives that environment's Scripts directory.

## Usage

Four commands — all identical (`a-` is the short one):

```powershell
audit-test
audit-code
audit-tests
a-
```
Bare words or flags — both work:

```powershell
audit-test                     # full audit
audit-test v                   # full audit, verbose
audit-test f                   # fix: auto-format (lint+black)
audit-test min                 # min: fast wiring + phd + quality
audit-test F                   # full: checks + raw output
audit-test w r h               # wiring+runtime high only
audit-test -p <dir>            # audit a specific project
audit-test -s "s q"            # skip whats in next value "suite + quality"
```

### Investigation tools

Beyond the audit itself, five commands for digging into a codebase:

| Command | Answers | Example |
|---|---|---|
| [`callgraph`](#cross-file-call-graph) | Who calls this, across files? Where is the bug behind this traceback? | `audit-test callgraph --from-traceback tb.txt` |
| [`graph`](#dependency-graph) | Which modules import this one, and what does it import? | `audit-test graph cli.py +3 -2` |
| [`deadcode`](#dead-symbol-triage) | Of the code nothing uses, which parts actually matter? | `audit-test deadcode` |
| [`bottleneck`](#bottleneck-finder) | What's slow — blocking calls in async code, CPU/memory hot spots? | `audit-test bottle tests` |
| [`prune`](#prune) | For this command and these outputs, which code did the work? | `audit-test prune --goal "out/*.png" -- python main.py` |

### Quick keys

| Key | Module | Runs |
|-----|--------|------|
| `p` | phd | exception discipline, security patterns, state bugs |
| `w` | wiring | dead symbols, test-only code, config drift |
| `r` | runtime | unbounded loops, timeouts, secrets in logs |
| `s` | suite | pytest, solo reruns, HEAD diff baseline |
| `q` | quality | black, ruff, mypy, CVE, coverage |
| `l` | lint | ruff lint |
| `b` | black | black format |
| `d` | deps | dependency scanner |

**Mode shortcuts:**

| Key | Does |
|-----|------|
| `h` | HIGH severity (default) |
| `m` | HIGH + MEDIUM severity |
| `v` | verbose output |
| `f` | auto-format (~1s) |
| `F` | full analysis |
| `fast` | skip slow checks |

### Full keyword reference

All forms work — bare words, `-short`, or `--long`:

| Bare | Short | Long | Does |
|---|---|---|---|
| **Severity** |
| `high` | `-h` | `--high` | HIGH only (default) |
| `medium` | `-m` | `--medium` | HIGH + MEDIUM |
| `info` | | `--info` | HIGH + MEDIUM + INFO |
| `all` | | `--all` | all findings |
| **Modes** |
| `fix` | `-f` | `--fix` | auto-format (quality) |
| `full` | `-F` | `--full` | complete analysis |
| `fast` | | `--fast` | skip slow checks |
| `verbose` | `-v` | `--verbose` | full detail output |
| `min` | | `--min` | fast: wiring + phd + quality + deps |
| `strict` | | `--strict` | exit non-zero on any FAIL/CRASH (default) |
| `report` | | `--report-only` | print findings but always exit 0 |
| **Options** |
| | `-p` | `--path PATH` | project directory |
| `skip` | `-s` | `--skip MODULES` | skip modules |
| | | `--json FILE` | write JSON report to FILE |
| | | `--sarif FILE` | write SARIF report (GitHub code scanning) |
| | | `--junit FILE` | write JUnit XML report to FILE |
| | | `--profile NAME` | enable a project-specific audit profile |
| | | `--config FILE` | path to `audit-code.toml` |
| | `-H` | `--help` | show help |
| **Core modules** |
| `phd` `p` | | `--phd` | PHD static audit |
| `wiring` `w` | | `--wiring` | wiring audit |
| `runtime` `r` | | `--runtime` | runtime audit |
| `suite` `s` | | `--suite` | test suite audit |
| `quality` `q` | | `--quality` | quality gates |
| `encoding` | | `--encoding` | source-encoding check |
| `syntax` | | `--syntax` | all language syntax checks |
| `python` | | `--python` | Python syntax only |
| `tests` | | `--tests` | non-Python test suites |
| `lint` `l` | | `--lint` | ruff lint |
| `black` `b` | | `--black` | black format |
| `deps` `d` | | `--deps` | dependency scanner |
| `req` | | `--req` | write `.requirements` (deps prints only by default) |
| **Security integrations** |
| `semgrep` | | `--semgrep` | semgrep (structural) |
| `bandit` | | `--bandit` | bandit (Python security) |
| `megalinter` | | `--megalinter` | MegaLinter umbrella scan (opt-in, slow) |
| **Language integrations** — SKIP if tool not installed |
| `eslint` | | `--eslint` | ESLint (JS/TS) |
| `prettier` | | `--prettier` | Prettier (JS/TS/CSS) |
| `checkstyle` | | `--checkstyle` | Checkstyle (Java) |
| `pmd` | | `--pmd` | PMD (Java) |
| `go-vet` | | `--go-vet` | go vet (Go) |
| `golangci-lint` | | `--golangci-lint` | golangci-lint (Go) |
| `clippy` | | `--clippy` | cargo clippy (Rust) |
| `rustfmt` | | `--rustfmt` | rustfmt (Rust) |
| `dotnet-format` | | `--dotnet-format` | dotnet format (C#) |
| `clang-tidy` | | `--clang-tidy` | clang-tidy (C++) |
| `cppcheck` | | `--cppcheck` | cppcheck (C++) |
| `htmlhint` | | `--htmlhint` | HTMLHint (HTML) |
| `stylelint` | | `--stylelint` | Stylelint (CSS/SCSS) |

The newer per-language linters — **PHPStan, RuboCop, SwiftLint, detekt,
dart analyze, Scalafix, Credo, zig fmt, Luacheck, HLint, ocamlformat** — have no dedicated
flag: they run automatically whenever their language is detected in the tree,
and SKIP cleanly when the tool isn't installed.

### Focus groups

Save file sets in `.audit-test-ignore` and run audits against them:

```powershell
audit-test focus add fast main.py cli.py   # create group
audit-test focus info                        # list all groups
audit-test focus fast                        # audit the 'fast' group
audit-test focus fast v /mnt/c/other         # verbose, from other path
audit-test focus path fast /mnt/c/other      # set group path
audit-test focus desc fast "quick checks"    # set description
audit-test focus del fast cli.py             # remove file from group
audit-test focus clear fast                  # delete group
```

### Ignore patterns

Manage `.audit-test-ignore` skip patterns directly:

```powershell
audit-test ignore add generated/             # add skip pattern
audit-test ignore info                       # list patterns
audit-test ignore del generated/             # remove pattern
audit-test ignore clear                      # remove all custom patterns
```

### Encoding check

Verify every text file decodes cleanly under a chosen encoding (strict — no
silent replacement). Binary files are skipped automatically.

```powershell
audit-test check utf-8         # every file must be valid UTF-8
audit-test check ascii         # pure ASCII only
audit-test check UTF-16        # names are case/space-insensitive
audit-test check GB 18030      # multi-word names → gb18030
audit-test check               # use the project's configured encoding
audit-test check utf-8 -p <dir>   # check another project
```

Set a project's expected encoding once in its `.audit-test-ignore` — then a
bare `check` (or a scan of that project) uses it:

```
#encoding utf-8
```

Precedence: explicit argument → the target's `#encoding` → `utf-8`. Exit code
is `0` when every file matches, `1` when any file doesn't.

The check also runs automatically inside a full/default audit (using the
configured encoding) — so `audit-test full` already includes it. Use the
standalone `check` command when you want to test a specific encoding on demand.

> `check utf-8` / `ascii` / `gb18030` are strict. `check utf-16` / `utf-32` are
> weaker — those decoders accept almost any even-length byte run, so they mainly
> catch truncated files rather than proving the encoding.

### Change gate

```powershell
audit-test gate               # judge working-tree diff vs HEAD
audit-test gate high           # block on new HIGH findings (default)
audit-test gate medium         # block on new HIGH+MEDIUM
audit-test gate fast           # skip mutation (G4)
audit-test gate --no-static    # skip the static baseline diff (G1)
audit-test gate --kill 80      # required mutant kill % (default 60)
audit-test gate -p <dir>      # gate a specific project
```

OCaml changes (`.ml` / `.mli`) get the same ladder where a toolchain-free
equivalent exists: G0 parses each changed file with the tree-sitter grammar
(cppo sources skipped), G1 runs the OCaml wiring/phd/runtime rules at HEAD and
with your changes, and G2 runs `dune test` — failing closed when dune or
`dune-project` is missing. G3 runs the suite under bisect_ppx (projects that opt
in with `(instrumentation (backend bisect_ppx))`) and fails on changed functions
or lines that never execute. There is no OCaml G4 (mutation testing): the
verdict lists it as NOT proven, and anything else that cannot run is listed the
same way — never counted as a pass.

Rust and C/C++ changes get all five rungs:

| Gate | Rust (`.rs`) | C / C++ |
|---|---|---|
| G0 syntax | tree-sitter grammar | tree-sitter grammar; in a CMake project, files it cannot read (macros) are left to G2's compiler |
| G1 static | Rust rules, HEAD vs changes | C/C++ rules, HEAD vs changes |
| G2 suite | `cargo test --workspace` | CMake build, then `ctest`; an empty suite fails |
| G3 execution | `cargo llvm-cov` (`cargo install cargo-llvm-cov`) | gcov, so the project must build with GCC |
| G4 mutation | built in: small bugs in the changed lines, each one compiled and tested | same |

G2 fails closed without cargo and a `Cargo.toml`, or CMake and a
`CMakeLists.txt`. Without its tool, G3 is listed as NOT proven, and so is code
the compiler never emitted (an unused C++ template, or code compiled out on this platform). Mutants that do not
compile are left out of the G4 score.

### Project profiling

Read and AST-parse every source file **once** to size up a project, or rank
sibling projects side by side:

```powershell
audit-test profile                    # structure/cost/features of the cwd
audit-test profile -p <dir>           # profile another project
audit-test profile --json out.json    # full profile as JSON

audit-test compare -p <root>          # rank every subproject under <root>
audit-test compare -p <root> --audit  # add wiring+phd HIGH counts (slower)
audit-test compare --skip a,b         # ignore named subdirs
```

`profile` reports structure (LOC, functions, classes, imports), parse cost,
architecture (monolith vs modular + pipeline stages), runtime/performance
signals, and — when configured — capability keyword buckets. `compare` lays
that out as one row per subproject; `--audit` adds a HIGH-findings column.
Python and OCaml sources are both profiled (for OCaml a module counts as a
class and the `.mli` decides the public API), and so are Rust (`pub` items) and
C/C++ (functions other files can link to, `public` methods); `--audit` counts HIGHs from every
detected language.

Domain vocabulary is **config-driven, never hardcoded**. With no config only
generic, language-level signals are reported. To specialise, add a `[profile]`
table to `audit-code.toml`:

```toml
[profile]
pipeline_verbs  = ["render", "apply", "process"]
heavy_libs      = ["numpy", "cv2", "torch"]
utility_markers = ["lerp", "clamp"]
capabilities    = { products = ["foo", "bar"] }
```

### Dead-symbol triage

Wiring tells you a symbol is dead; `deadcode` tells you whether it matters —
sorting each into **critical** (a pipeline/feature function that never runs),
**utility** (a harmless helper), or **other** (verify manually):

```powershell
audit-test deadcode                   # classify dead symbols in the cwd
audit-test deadcode -p <dir>          # another project
                                      # (Python + every portable-wiring
                                      #  language: Go, Rust, OCaml, …)
audit-test deadcode --json out.json
```

Buckets are driven by the same `[profile] pipeline_verbs` / `utility_markers`
config as profiling.

### Surgeon — surgical & cross-file edits

Precise, line-numbered edits for agent workflows — no text matching, no
escaping fragility. Every edit auto-runs black + ruff (`--no-format` to skip):

```powershell
audit-test surgeon replace <file> <start>:<end> <content>      # overwrite lines
audit-test surgeon insert <file> <line> <content>              # insert after line
audit-test surgeon dry-run <file> <start>:<end> <content>      # preview without writing
audit-test surgeon batch <fixes.json>                          # apply many fixes
audit-test surgeon copy <src> <s>:<e> <dest> <after>           # copy lines across files
audit-test surgeon replace-cross <src> <s>:<e> <dest> <s>:<e>  # overwrite dest range with src
audit-test surgeon port <src> <dest> <function>                # move a function + its imports
```

`port` finds a function in `<src>` (a file or a project directory), copies it
into `<dest>`, and brings along only the imports it actually references that
`<dest>` is missing.

### Context scanner

Quickly grab lines around a finding for context before fixing:

```powershell
audit-test scan file.py 42               # ±3 lines around line 42
audit-test scan file.py 42 +5            # 5 lines after
audit-test scan file.py 42 -5            # 5 lines before
audit-test scan file.py 42 +5 -2         # 5 after, 2 before
audit-test scan file.py 15:30            # exact range
audit-test scan file.py 42 --json        # machine-readable output
```

### Dependency graph

Trace import relationships — same vibe as scan:

```powershell
audit-test graph cli.py              # ±2 steps (default)
audit-test graph cli.py +5            # 5 downstream (what it imports)
audit-test graph cli.py -3            # 3 upstream (what imports it)
audit-test graph cli.py +5 -3         # 5 forward, 3 back
audit-test graph cli.py +5 -3 --json  # machine-readable for agents
audit-test graph cli.py -p <dir>      # graph another project (default: cwd)
```

The graph walks **11 languages** — Python, JS/TS, Rust, Go, Java, Kotlin,
Swift, PHP, C#, C/C++ and OCaml — and also reports **cross-language edges**:
subprocess calls and FFI bindings that jump from one language into another.

Add `--def <name>` to drop from file level to function level — an intra-file
call graph showing what a def calls and which defs call it:

```powershell
audit-test graph cli.py --def main            # callers/callees of main(), ±2
audit-test graph cli.py --def main +3 -2      # 3 levels of callees, 2 of callers
audit-test graph cli.py --def main --json     # machine-readable for agents
```

Same 11 languages (Python via `ast`, the rest via the installed tree-sitter
grammars). Edges are name-based within one file: `obj.method()` reduces to
`method`, so cross-file calls and dynamic dispatch aren't resolved. For a
Python call graph that follows calls across files, use
[`callgraph`](#cross-file-call-graph).

### Cross-file call graph

`callgraph` builds a function-level graph over a whole Python project — one
node per module, class, function and method — and labels every edge with how
it was resolved: **L1** imports (aliases, relative imports, `__init__`
re-exports), **L2** the class system (`self`/`cls`/`super()`, inherited
methods, `X()` → `__init__`, typed instances), **L3** name-based guesses for
`obj.m()` with an unknown type (opt-in, `--guess`). Standard library only.

OCaml sources join the same graph (via the tree-sitter grammar): a module per
`.ml`, its nested modules, and every function `let` including local helpers
(`Uri.Path.remove_dot_segments.loop`). Calls resolve lexically through
parameters, local helpers, `open` / `M.( … )` / `let open M in`, `include`,
value aliases (`let f = M.g`), module aliases (`module T = Other_file`) and
dune's `Lib.Module` wrapping; everything else counts as external. All OCaml
edges are L1. Calls through functors or first-class modules are not resolved.

Rust and C/C++ join it the same way. Rust paths follow `use` lines, globs,
re-exports and the crate layout, and calls inside macros (`assert_eq!(f(1), 2)`)
count. C++ names are looked up through classes, bases, namespaces and `using`;
overloads are told apart by argument count, and `static` functions stay in their
file. Method calls resolve when the receiver's type is written down (parameters,
declarations, fields, return types), seen through `Box`/`Option`,
`unique_ptr`/`vector` and the like. A call on a trait or a virtual method also
gets an **L2** edge to each implementation. Generic receivers, closure
parameters and C macros are not resolved.

```powershell
audit-test callgraph                              # summary: nodes, edges by level, unresolved calls
audit-test callgraph --callers Engine.step        # who calls it (depth 3; --depth N)
audit-test callgraph --callees pkg/core.py:120    # what the def spanning that line calls
audit-test callgraph --subgraph a.f,b.g,C.m       # these nodes + edges between them
audit-test callgraph --rank                       # top nodes by PageRank
audit-test callgraph --rank --top 20              # more results (default 10)
audit-test callgraph --guess                      # + L3 name-based edges for obj.m()
audit-test callgraph --from-traceback tb.txt --issue issue.txt   # ranked suspects
audit-test callgraph --from-symbols parse,Engine.step            # same, no traceback
audit-test callgraph --issue issue.txt            # same, starting from names the issue mentions
audit-test callgraph --json                       # node-link JSON (nodes carry file/lines/text)
audit-test callgraph --json --no-text             # same, without node source text
```

`--from-traceback` reads a Python traceback or pytest's own failure report
(saved output of a failing `pytest` run works as-is), or an OCaml backtrace
(`Raised at … in file "x.ml", line N` / `Called from …`; run with
`OCAMLRUNPARAM=b`), a Rust panic (with `RUST_BACKTRACE=1`, else just the panic
site), or an AddressSanitizer, gdb or Valgrind stack. Localization walks both
ways from every frame — up to callers, down to callees — and flags the
functions whose return values flowed into the crashing line (`feeds-crash`):
the usual culprit has already returned, so it is not on the stack. Candidates
are scored by distance, being on the stack, feeding the crash, PageRank and
name overlap with the issue text; test helpers off the stack are pushed down.

Every setting is optional; override any of them in a `[callgraph]` table in
the target project's `audit-code.toml`:

| Key | Default | What it does |
|---|---|---|
| `depth` | `3` | how many calls to walk from each starting point (`--depth` overrides) |
| `top` | `10` | how many results to show (`--top` overrides) |
| `guess_cap` | `5` | with `--guess`, skip a method name defined in more places than this |
| `w_dist` | `1.0` | weight for closeness to the crash or named symbol |
| `w_stack` | `0.5` | bonus for being a frame in the traceback |
| `w_feed` | `1.5` | bonus for producing a value the crashing line used |
| `feed_hops` | `3` | how many assignments back to trace values into the crashing line |
| `w_rank` | `0.3` | weight for PageRank (how central the function is) |
| `w_name` | `0.8` | weight for the function name sharing words with the issue text |
| `test_penalty` | `1.0` | penalty for test code that isn't on the stack |
| `issue_seeds` | `10` | with `--issue` alone, how many matching functions to start from |
| `stopwords` | general filler (`the`, `get`, `self`, …) | words ignored when matching names to the issue |

```toml
[callgraph]
depth = 4
top = 20
w_name = 1.2
```

A file that fails to parse, or any unit (module, class, function body) that
trips an internal resolution fault, is skipped and listed in the summary with
its reason — the rest of the graph is still built.

### Bottleneck finder

Find performance bottlenecks two ways — a static async scan plus an optional
scalene runtime profile:

```powershell
audit-test bottle                     # static: BOTTLE1 await-in-loop (MEDIUM),
                                      #         BOTTLE2 sync I/O in async def (HIGH)
audit-test bottleneck                 # same command
audit-test B                          # same command
audit-test bottle tests               # + scalene profile of the pytest suite
audit-test bottle app.py              # + scalene profile of a script
audit-test bottle quality             # per-gate timing of `audit-test --quality`
audit-test bottle -p <dir>            # another project
audit-test bottle --json out.json     # machine-readable findings
```

OCaml projects get the same static scan from the OCaml AST pass: BOTTLE2 is a
blocking call inside an Lwt/Eio function, BOTTLE1 a sequential `Lwt_list.*_s`.
On a dune project `bottle tests` runs `dune test --force` with a trace file and
ranks the slowest commands it spawned (test executables, compiler steps) — no
scalene needed (dune 3.22+'s csexp trace is converted with `dune trace cat`).

Rust projects too: BOTTLE2 is a blocking call (`std::fs`, `thread::sleep`, …) in
async code, BOTTLE1 an `.await` inside a `for` loop, and `bottle tests` ranks the
slowest `cargo test` binaries, compile time excluded.

The runtime profile needs `pip install scalene` and reports the top-15 lines
by CPU % / peak memory. Exit code is 1 when any BOTTLE2 (HIGH) finding exists.

### Prune

`deadcode` asks "does anything use this?". `prune` asks "for **this** command
and **these** output files, which code did the work?" — it runs the command,
records what executed and which files were written, and slices back from the
goal outputs (draft; Python only):

```powershell
audit-test prune --goal "out/*.png" -- python main.py render   # keep/cut report
audit-test prune -g "out/*.png" --lines -- python main.py      # + cuttable line ranges
audit-test prune ... --save-trace run.json                     # keep the recording
audit-test prune --trace run.json -g "out/a.png"               # re-slice it, no rerun
audit-test prune ... --json prune.json                         # machine-readable
```

How it works and its limits: [docs/prune.md](docs/prune.md).

### Speed

A full `audit-test` runs the test suite under coverage **once**: the `suite`
audit produces the data and quality's Q5 (per-def execution proof) reuses it —
no second run. Quality-only mode (`audit-test q v`) has no suite to share with,
so Q5 **caches the coverage** keyed by a byte-fingerprint of every source and
test file. Re-running `q` with unchanged code reuses that cache (≈20× faster);
any edit busts the fingerprint and reruns. Force a fresh run with:

```powershell
$env:AUDIT_NO_Q5_CACHE = "1"    # PowerShell — disable the Q5 coverage cache
```

Other fast paths: `audit-test min` runs only wiring + phd + quality.

**v0.5 optimization stack** (60% faster than v0.4):
- **Direct imports**: phd + wiring wrappers import `audit_phd`/`audit_wiring`
  directly instead of subprocess-calling them (~50% gain)
- **AST walk caching**: per-file `ast.walk()` called once and cached (22 walks → 1, ~12% gain)
- **Parallel quality tools**: black ∥ ruff ∥ mypy ∥ pip-audit run simultaneously
  via ThreadPoolExecutor (6× faster quality module in full mode)
- **Background suite**: pytest suite starts immediately and overlaps with all
  other audits — results display inline at the end
- **pytest-xdist**: `audit-test[python]` includes `pytest-xdist`. Suite auto-detects
  it and runs `pytest -n auto`. Falls back to sequential if absent.
- **Background linters**: lint, black, semgrep, bandit, deps run concurrently
  with wiring/phd/runtime

### Standalone scripts

The audit scripts also run on their own, without the CLI wrapper. They
import the `audit_code` package, so install it (or put `src/` on
`PYTHONPATH`) and run them from a checkout; `--path <dir>` audits another
project:

```powershell
python src/audit_code/adapters/python/audit_wiring.py         # dead symbols, config drift
python src/audit_code/adapters/python/audit_wiring.py --dead-json dead.json   # + structured dead-symbol export
python src/audit_code/adapters/python/audit_phd.py            # exception discipline, security patterns
python src/audit_code/adapters/python/audit_phd.py --min-severity=HIGH   # HIGH findings only
python src/audit_code/adapters/python/audit_runtime.py        # timeouts, log hygiene, prompt contracts
python src/audit_code/adapters/python/audit_suite.py          # run pytest, classify failures
python src/audit_code/adapters/python/audit_quality.py        # black, ruff, mypy, CVE, coverage
python src/audit_code/engines/audit_gate.py       # judge working-tree diff vs HEAD
python src/audit_code/engines/run_all_audits.py   # orchestrate all five into one report
```

How the package is organised (one folder per language, shared engines, the
language registry) is described in [docs/architecture.md](docs/architecture.md).

## The stack

| Audit | Question it answers | Full rules |
|---|---|---|
| wiring | **Is it connected?** Dead symbols, test-only code, config key drift — framework-aware (FastAPI routes, Alembic migrations) | [docs/wiring.md](docs/wiring.md) |
| phd | **Does it meet the bar?** Exception discipline, security patterns, state bugs | [docs/phd.md](docs/phd.md) — 55 rules |
| runtime | **Will it hang or crash?** Unbounded loops, missing timeouts, secrets in logs | [docs/runtime.md](docs/runtime.md) — 13 checks |
| suite | **Is the test suite healthy?** Runs pytest, classifies real vs pollution failures | [docs/suite.md](docs/suite.md) |
| quality | **External gates + execution truth.** Black, ruff, mypy, CVE scan, coverage | [docs/quality.md](docs/quality.md) — Q0-Q8 |
| encoding | **Is the source the right encoding?** Strict-decodes every text file (UTF-8 by default; configurable) | `#encoding` + `check` |
| integrations | **External tools.** semgrep, bandit, opt-in MegaLinter, +24 native linters across 18 languages | [docs/integrations.md](docs/integrations.md) |

> **wiring, phd and runtime aren't Python-only.** Python gets the full
> `ast`-based rules; every other language gets a **portable, dependency-free
> subset** (dead symbols, swallowed errors, dynamic `eval`, hardcoded secrets,
> debt markers, unbounded loops) — see [Polyglot audits](#polyglot-audits).

## Languages

Auto-detects **22 languages** through 20 adapters (marker files or source
files anywhere in the tree, root included). Python runs the full five-audit
stack. Every other language gets a **real** syntax check, its native test
suite, **and a wiring/phd/runtime pass** — and when a required toolchain is
missing, the result is an honest `SKIP` with the install hint, never a fake
pass:

| Language | Detection | Syntax check | Test suite | Semantic¹ |
|---|---|---|---|---|
| Python | `pyproject.toml`, `setup.py`, `*.py` | `ast.parse` per file (built-in) | pytest (via `suite` audit) | full `ast` |
| JS / TS | `package.json`, `*.js`, `*.ts` | `node --check`; TS via `tsc --noEmit` (TS1xxx only) | `npm test` (real script only) | ✓ |
| Java | `pom.xml`, `build.gradle`, `*.java` | `javac -proc:none` (parse errors only; classpath noise not judged) | `mvn test` / `gradlew test` | ✓ |
| Go | `go.mod`, `*.go` | `gofmt -l -e` (parse + format drift) | `go test ./...` | ✓ |
| Rust | `Cargo.toml`, `*.rs` | `cargo check` | `cargo test` | ✓ AST³ |
| C# | `*.cs` | `dotnet build` (SKIP if restore fails) | `dotnet test` | ✓ |
| C / C++ | `CMakeLists.txt`, `Makefile`, `*.c(pp)` | `gcc/clang -fsyntax-only` or `cl /Zs` per unit | `ctest` (if `build/` exists) | ✓ AST³ |
| Kotlin | `*.kt`, `*.kts` | `kotlinc` | `gradlew test` | ✓ |
| Swift | `*.swift` | `swiftc -typecheck` | `swift test` | ✓ |
| PHP | `*.php`, `*.phtml` | `php -l` | `vendor/bin/phpunit` | ✓ |
| Ruby | `*.rb` | `ruby -c` | `rake` | ✓ |
| Dart | `*.dart` | `dart analyze` | `dart test` | ✓ |
| Scala | `*.scala` | `scalac` | `sbt test` | ✓ |
| Elixir | `*.ex`, `*.exs` | `elixirc` | `mix test` | ✓ |
| Zig | `*.zig` | `zig ast-check` | `zig test` | ✓ |
| Lua | `*.lua` | `luac -p` | — | ✓ |
| Haskell | `*.hs`, `*.lhs` | `stack`/`cabal` dry-run, else `ghc -fno-code` | `stack test` / `cabal test` | phd/runtime¹ |
| OCaml | `dune-project`, `*.ml`, `*.mli` | `dune build @check` (SKIP without `dune-project`) | `dune test` | ✓ AST² |
| HTML / CSS | `*.html`, `*.css`, `*.scss` | tag-balance / brace-balance (structural, stdlib) | — | — |
| SQL | `*.sql` | `sqlfluff parse` (ANSI; SKIP if not installed) | — | phd/runtime¹ |

¹ Wiring/phd/runtime via the [Polyglot audits](#polyglot-audits) engine —
portable rules for every language, plus a **deep tree-sitter AST pass** for
JS/TS, Rust, Go, Java, C#, Kotlin, Swift, PHP, C/C++ and OCaml. Haskell and
SQL get phd + runtime but not wiring (exports make dead-symbol detection
unreliable there).

² OCaml wiring reads exports from the `.mli`: only top-level values an
interface hides can be flagged dead; an `.ml` with no `.mli` (or whose `.mli`
uses `include` / `module type of`) is treated as all-public — except modules
of a dune `executable`/`test`, which are private to that program and fully
checked. `_build/` and `_opam/` are never scanned. OCaml rules run on
comment-masked source (nested `(* *)`). The AST pass adds raising lookups with
no enclosing handler (`Hashtbl.find`, `int_of_string`, … — skipped where
`Base`/`Core` shadow them), silent catch-all handlers in any case position,
`==` against a literal, god functions, blocking calls (`Unix.sleep`,
`Unix.read`, `In_channel.input_all`, `Sys.command`, …) inside a function that is
Lwt/Eio code (HIGH), and sequential `Lwt_list.*_s` (MEDIUM) — the last two are
also what `bottle` reports as BOTTLE2 / BOTTLE1 for OCaml. Dependencies
pinned in `*.opam.locked` / `dune.lock/` are checked against the OSV database
(OCaml's OSEC advisories) by the `opam-osv` step — the OCaml counterpart of
pip-audit; SKIP without a lockfile or network (`AUDIT_NO_NETWORK=1` disables).
The `opam-deps` step is the counterpart of `deps`: every library a dune
`(libraries …)` / `(pps …)` field uses must be declared in a `*.opam`
`depends` — MEDIUM in shipped stanzas, INFO in dev-only ones (benchmarks,
examples).

³ Comments and strings never count as code in Rust or C/C++, and Rust test code
is left out of the rules. C/C++ wiring covers `static` and anonymous-namespace
functions in source files, the only ones no other file can call. Beyond the
usual rules, both packs flag SQL built from strings (HIGH), locks taken in
opposite order by two functions, identical function bodies, and tests that
assert nothing (INFO). Crates pinned in `Cargo.lock` are checked against OSV
(RustSec) by the `cargo-osv` step: vulnerabilities HIGH, unsound APIs MEDIUM,
unmaintained crates INFO.

Restrict detection with `[audit] languages = ["python", "go"]` in
`audit-code.toml` (empty list = auto-detect all).

### Polyglot audits

The deep audits go multi-language in two tiers. Python keeps its full
55-rule `ast` engine; every other language gets a **dependency-free, portable
rule set** (91 phd + 34 runtime regex rules across 20 languages) driven by a per-language
`LangSpec` (file extensions, how a definition looks, which rules apply).
Detection is by extension in a single tree walk, so a language needs **no
toolchain** — pure-Kotlin or pure-Elixir repos are scanned out of the box.

On top of that, ten languages get a **deep tree-sitter AST pass** — 101
structural rules that regex can't reach: `useState` state that's never read,
empty catch blocks found by node type (not brace-guessing), unsafe casts,
`goto`, `using namespace` in headers, god functions, and more. Each grammar
comes with its language's extra (`audit-test[rust]`); without it, that
language's AST pass reports an explicit `SKIP` — never a silent downgrade.

**21 languages** carry rules today:

| Tier | Languages |
|---|---|
| Deep AST (tree-sitter) + portable rules | JS/TS, Rust, Go, Java, C#, Kotlin, Swift, PHP, C/C++, OCaml |
| Portable rules (wiring/phd/runtime) | Ruby, Dart, Scala, Elixir, Zig, Lua, Haskell, SQL, CSS/SCSS |

What each portable audit looks for:

- **wiring** — dead symbols: a definition (function/class/method) whose name is
  never referenced anywhere else. Conservative — exported/`pub`/capitalised API
  and entry points are never flagged, so it under-reports rather than cries wolf.
  In C/C++ only functions with internal linkage are judged. (Disabled for Haskell
  and SQL, where exports make it unreliable.)
- **phd** — swallowed errors (empty `catch`), catch-all handlers, dynamic code
  execution (`eval`, `new Function`, `Code.eval`, `load`), hardcoded secrets,
  JS loose equality and React-hooks misuse, Go `if err != nil {}` and
  mutex-by-value, Rust `.unwrap()`/`panic!` and blocking I/O in async code,
  Java `String ==`, C# sync-over-async, Swift `try!`/`fatalError`/force-unwrapped
  optionals, Kotlin `!!`/`GlobalScope`, unsafe C (`gets`/`strcpy`, unchecked
  `malloc`), PHP SQL string interpolation, Haskell `unsafePerformIO`, OCaml `Obj.magic` /
  `Marshal.from_*` / `input_value` / shell-invoking `Sys.command` and `sh -c`,
  manual `Mutex.lock`, `nan` comparisons, SQL
  `DELETE`/`UPDATE` without a `WHERE`.
- **runtime** — debug leftovers (`console.log`, `System.out.println`,
  `var_dump`, `IO.inspect`), debt markers (TODO/FIXME/XXX/HACK), unbounded loops,
  `SELECT *`, CSS `!important` abuse and z-index escalation.

Findings surface per language as `javascript-wiring`, `go-phd`, `rust-runtime`,
`kotlin-phd`, etc. A language with no rule set returns an honest `SKIP`. The
`[audit] languages = [...]` allow-list and `--wiring`/`--phd`/`--runtime` module
flags apply to these exactly as they do to the Python audits.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Audits completed, passed |
| 1 | Completed but blocking problems found |
| 2 | Setup or configuration error |
| 3 | Required audit or tool crashed |
| 4 | No supported language detected |

### Severity levels

Every finding has a severity: **HIGH**, **MEDIUM**, or **INFO**. Default reports
HIGH only. Use `--medium`, `--info`, or `--all` to expand. The `phd` audit
supports `--min-severity=HIGH` when run standalone.

## The gate

`audit-test gate` judges **only your working-tree diff vs HEAD**, inside a
disposable git worktree:

- **G0** syntax — changed files must parse
- **G1** static regression — no new HIGH findings vs HEAD
- **G2** suite green — full test suite passes
- **G3** execution proof — every changed def + line executes under tests
- **G4** mutation kill — injected bugs in changed lines must be caught

## Design

- **Fail-closed.** Crash, missing summary, unparseable file — all failures, never passes.
- **Name-level vs execution-level.** "Test mentions this" and "body ran" are different facts.
- **Judge the diff, not the history.** Legacy findings are baseline; only regressions fail.
- **Honest limits.** No static tool promises semantic correctness — this stack narrows the gap.

## Configuration
### `.audit-test-ignore`

Skip directories or files from all scans. Drop this file in your project root.
One pattern per line, `#` for comments. Built-in defaults are always applied
(`.venv`, `node_modules`, `.git`, `__pycache__`, `dist`, `build`, etc.).

Use `#only` blocks to focus audits on specific files:

```
# .audit-test-ignore
generated/
third_party/
*.pb2.py

#only
fast=[src/main.py,src/cli.py]
slow=[src/quality.py] /mnt/c/other  | full sweep
#only
```

Group format: `name=[file1,file2] [/path_override] [| description]`

Patterns match directory/file name parts (exact match, not substring).

Declare the project's expected source encoding with `#encoding` — used by
`audit-test check` (see [Encoding check](#encoding-check)):

```
#encoding utf-8
```

### `# audit: ok`

Add `# audit: ok` to the end of any line to suppress a finding on that line.
Use sparingly — every suppression is counted in the summary.

Applies to the `phd`, `runtime` **and** `wiring` audits. For wiring, the
annotation is honored on the `def`/`class` line — or on the closing `):` line
of a multi-line signature, the natural place to put it.

Only suppress when the audit is **wrong**: env-var-gated code paths, CLI entry
points that can't be covered, and parse-time helpers wiring can't detect through
its import-graph walk.

### `#needs fix`

For known issues you can't fix right now but don't want to suppress. Unlike `# audit: ok`,
this does NOT silence the finding — the annotation flags acknowledged debt.
Grep the codebase for the current list, or see [ROADMAP.md](ROADMAP.md#needs-fix-inventory).

## Requirements

| Tool | Required | Used by |
|------|----------|---------|
| Python 3.10+ | ✓ | all modules |
| git | ✓ | gate, suite baseline, wiring (repo root detection) |
| pytest | ✓ | suite, quality (Q5 coverage) |
| `coverage` | — | quality Q5 (def execution proof) |
| `black` | — | quality Q1 / `fix` mode |
| `ruff` | — | quality Q2 / `lint` / `fix` mode |
| `mypy` | — | quality Q3 (type checking) |
| `pip-audit` or `safety` | — | quality Q4 (CVE scan) |
| `mutmut` | — | quality Q8 / gate G4 (mutation testing) |
| `semgrep` | — | security integration (structural) |
| `bandit` | — | security integration (Python SAST) |

**Native linters** (auto-detected per-language; honest SKIP if tool not installed):

| Language | Tools |
|----------|-------|
| JS / TS | `eslint`, `prettier` |
| Java | `checkstyle`, `pmd` |
| Go | `go vet`, `golangci-lint` |
| Rust | `cargo clippy`, `rustfmt`, `cargo-osv` advisory scan of `Cargo.lock` (network), `rust-coverage` functions never run under `cargo test` (cargo-llvm-cov) |
| C# | `dotnet format` |
| C / C++ | `clang-tidy`, `cppcheck`, `cpp-coverage` functions never run under `ctest` (CMake + GCC; builds the project, so only when selected by name) |
| HTML / CSS | `htmlhint`, `stylelint` |
| SQL | `sqlfluff` |
| PHP | `phpstan` |
| Ruby | `rubocop` |
| Swift | `swiftlint` |
| Kotlin | `detekt` |
| Dart | `dart analyze` |
| Scala | `scalafix` |
| Elixir | `credo` |
| Zig | `zig fmt` |
| Lua | `luacheck` |
| Haskell | `hlint` |
| OCaml | `ocamlformat` (via `dune build @fmt`; needs `.ocamlformat`), `opam-osv` CVE scan of locked deps (network), `opam-deps` undeclared dune libraries, `ocaml-coverage` functions never run under `dune test` (bisect_ppx; OCaml's Q5) |

Plus **MegaLinter** as an opt-in umbrella scan (`audit-test megalinter`) —
thorough but slow, so it never runs by default.

## License

This work is licensed under the Creative Commons Attribution-NonCommercial-NoDerivatives 4.0 International License (CC BY-NC-ND 4.0).

© Yosef Bunick. All rights reserved.

You are free to:

Share — copy and redistribute the material in any medium or format

Under the following terms:

Attribution — You must give appropriate credit, provide a link to the license, and indicate if changes were made.
NonCommercial — You may not use the material for commercial purposes.
NoDerivatives — If you remix, transform, or build upon the material, you may not distribute the modified material.

License details: https://creativecommons.org/licenses/by-nc-nd/4.0/

This license applies unless otherwise explicitly stated within specific files or directories of this repository.

For permission to monetize, distribute modified versions, remix, sublicense, or commercially use this repository, please contact the creator directly.

**AI Training Restriction.** No part of this work may be used as training data to train, fine-tune, or otherwise build machine learning models (including large language models, code generation models, or embeddings) without explicit written permission. This restriction applies regardless of whether the output is distributed or kept private. Using this tool to evaluate or benchmark model output is permitted.
