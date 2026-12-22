# Architecture

How `src/audit_code/` is laid out, and what goes where.

The rule: **if code only makes sense for one language, it lives in that
language's folder. If it runs the same way for every language, it is an
engine.** Engines reach a language only through its record in the language
registry, never by importing `audit_code.adapters.<lang>` directly.
`tests/test_layout.py` enforces this.

## Module map

```
src/audit_code/
  __main__.py            python -m audit_code
  cli/                   the audit-test / audit-code command
    dispatch.py            main(): routes argv to a command
    audit.py               the default audit run (module selection, flags)
    args.py                helpers shared by commands
    commands/              one file per command: gate, focus, check, profile,
                           scan, graph, prune, bottleneck
  core/                  shared by everything; exactly one copy each
    audit_shared.py        file discovery (should_audit, SKIP_PARTS), encoding
    models.py              Finding, AuditResult, Severity
    config.py              audit-code.toml settings
    audit_config.py        numeric limits shared by the audit scripts
    paths.py               where the package and its run-by-path scripts live
    project.py             find the target project's root
    encoding_check.py      the universal source-encoding gate
    _tool_runner.py        run an external tool, map exit codes to a result
  engines/               language-neutral machinery
    polyglot/              regex/AST rule runner for non-Python languages
                           (types.py, engine.py, shared_rules.py)
    runner.py              schedules every audit for a run
    audit_gate.py, gate.py the per-change verdict (G0-G4)
    graph.py, defgraph.py  import graph and per-file def graph
    callgraph.py           cross-file call graph, --from-traceback ranking
    profiler.py            project profile / compare
    prune.py, prune_trace.py, surgeon.py, run_all_audits.py
  adapters/              one folder per language
    _language.py           the Language record and its hook types
    _registry.py           the one explicit list of languages
    base.py                LanguageAdapter: detection, syntax check, tests
    <lang>/
      adapter.py           detection, syntax check, native test suite
      spec.py              polyglot rules (+ load_ast_check for an AST pack)
      phd.py / ast_rules.py  tree-sitter rule pack, where one exists
      imports.py           import graph: parse + resolve imports
      defgraph.py          def graph: def and call node types
      tools/               linters that only check this language
      ...                  anything else only this language needs
                           (ocaml, rust, cpp: gate.py, hooks.py,
                            coverage.py, profile.py, callgraph.py, ...)
  integrations/          tools that cover many languages: semgrep, megalinter
  reporting/             JSON, SARIF and JUnit output
```

## The language registry

`adapters/_registry.py` lists every language once, as a `Language` record
(`adapters/_language.py`). Each field is a hook; `None` (or empty) means the
language does not support it:

| Hook | Used by | What it is |
|---|---|---|
| `adapter` | runner | detection, syntax check, native test suite |
| `spec`, `aliases`, `load_ast` | polyglot engine | rules, other names, AST rule pack |
| `tools` | integrations, runner | `Tool(name, label, module, auto=True)`; `auto=False` runs only when selected |
| `imports` | `graph` | `ImportSteps`: extensions, resolver, cross-language patterns |
| `def_graph` | `graph --def` | `DefGraphSteps`: extensions, builder |
| `gate` | `gate` | `GateSteps`: source filter, G0 syntax, remaining rungs |
| `bottleneck` | `bottle` | `BottleneckSteps`: static findings, suite timing |
| `load_callgraph`, `parse_backtrace` | `callgraph` | add the language to the call graph; read its backtraces |
| `profile` | `profile`, `compare` | per-file stats |
| `packages` | every command | import names of the language's pip extra; missing ones are reported with the install command |

The list is explicit on purpose. Auto-discovery would hide which languages
are wired up, and the wiring audit would report every language as dead code.

Hook modules are imported when the registry loads, so they must not import
tree-sitter at module level: a missing grammar has to surface inside the
hook as a SKIP, not break every command. A layout test checks this.

## Python, the reference language

Python's six audits (wiring, phd, runtime, deps, quality, suite) live in
`adapters/python/` like any other language's code. They are also the core of
every run: the runner schedules the test suite in the background with
coverage so `quality` can reuse it, and a few engines reuse Python helpers.
Those direct calls are listed, with a reason each, in
`KNOWN_IMPORT_LEAKS` / `KNOWN_EXTENSION_LEAKS` in `tests/test_layout.py`.
That list may only shrink: a new entry needs a reason there.

The audit scripts (`adapters/python/audit_*.py`, `engines/audit_gate.py`,
`engines/run_all_audits.py`) run by file path. Their locations are in
`core/paths.py`, so moving one means editing that table only. The wiring and
runtime audits skip them when auditing this package
(`is_own_audit_script`), because they hold the rules' own patterns.

## Adding a language

1. Create `adapters/<name>/` with whatever the language supports:
   `adapter.py` (a `LanguageAdapter`), `spec.py` (a `LangSpec`), and any of
   `imports.py`, `defgraph.py`, `tools/`.
2. Add one `Language("<name>", ...)` line to `adapters/_registry.py`,
   passing only the hooks you implemented.
3. Run the layout test: `python -m pytest -q -p no:logfire tests/test_layout.py`.
   It checks that the folder name matches a registered language, that tools
   live in their language's folder, and that hook modules load without
   tree-sitter.
4. Finish with the checks in `CONTRIBUTING.md` (Workflow): every module
   `[PASS]`, no HIGH findings.

Engines, the CLI and the runner need no changes: they read the registry.
