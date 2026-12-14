# prune — keep only what one command needs for the outputs you want

**Status: rough draft** (`src/audit_code/engines/prune.py` + `prune_trace.py`, `tests/test_prune.py`).

`deadcode` asks "does anything use this?". prune asks "for **this** command and
**these** output files, which code did the work that ended up in them?"

```bash
audit-test prune -p work15 --goal "out/sheets/*.png" --lines -- python main.py render --method gap --target light1 --map-levels 3 --strokes
```

## How it works

1. **Record** (`prune_trace.py`, runs in the target's own interpreter): records
   which project lines ran, the runtime call edges (caller line → callee def), and
   every file read or written, with the project call stack at that moment.
   Python ≥3.12 uses `sys.monitoring`; older versions fall back to `settrace`.
   Python-level `open()` is caught through an audit hook. C writers such as
   `cv2.imwrite` come from the `[prune] writers` list.
2. **Slice** (`prune.py`): a backward walk from the statements that wrote the goal
   files, limited to lines that actually ran:
   - data: names a needed statement uses → the statements that assign or mutate them
   - control: the enclosing `if`/`for`/`while`/`with`/`except` headers, plus `break`/`continue`
   - calls: runtime edges → the callee's `return`s and its side effects (parameters, attributes, globals)
   - attributes: `x.foo` → every executed `.foo = …`; `import m` + `m.X` → X in m
   - stack: every caller frame on the way to a goal write
   - sink followers: `fh.write(data)` after `open(goal)`
   - import time: a module that kept code imports runs its whole top level, so its
     executed top-level statements stay, and so do the bodies of kept classes. A `def`/`class` stays only
     when a kept statement loads its name (`MODE = {'k': _scr}` keeps `_scr`).
     Imports are taken from the recording too, so `importlib`, `sys.path`-relative
     names and imports inside functions count.

## Output

- Each file is one of **KEEP**, **CUT (ran)** or **CUT (never ran)**.
- Inside kept files, each function is one of **trim** (needed, with the line ranges that ran but aren't needed, shown with `--lines`), **cut (ran)** or **cut**.
- **DATA** lists:
  - the inputs the slice reads: ship them, or make them with another run (the scan `.npz` case)
  - the goal outputs
  - side outputs nobody asked for
- `--json FILE` writes the full report, including a `why` entry for every kept statement.
- `--save-trace` / `--trace` re-slice a run without running it again.

## Config (`audit-code.toml`)

```toml
[prune]
writers = ["cv2.imwrite"]             # C-level file writers to catch
non_mutating = ["print", "*.save"]    # call shapes that don't change their arguments
timeout = 0
```

## Known limits

- **Mutation:** detected from the shape of the code. A statement-level call is
  assumed to change its arguments unless it matches `non_mutating`, or its
  project callees provably change nothing. Mutation through aliases is missed.
- **Granularity:** attributes are tracked by name only, so every `.foo =` counts
  for any `x.foo`. That over-keeps, which is the safe direction.
- **Values vs files:** goals are files only. Return values as goals (e.g. `process_photo()`'s dict) are not done yet.
- **Containers are one value:** a dict/list counts as needed as a whole. Seen on
  work15: `renderer._plan_palette` asks *every* product plan for its tone, so
  lip/brow/eyeliner are kept although only contour/highlight reach the sheet.
  Use `--json` → `why` to spot these; per-key tracking is future work.
- **Import-driven keeps:** a file stays when kept code imports it, even if
  nothing from it reaches the goal. Stripping the unneeded import lines as well is
  `--emit` work.
- **One run:** a branch that only another input would hit is reported as "never
  ran". Union several runs before cutting.
- **No checking yet:** nothing re-runs the pruned copy to prove the outputs are identical.

## First real run (work15, 2026-10-09)

`render --method gap --target light1 --map-levels 3 --strokes`, goal = the sheet PNG:
79 files → 42 keep · 16 ran-unused · 21 never ran; 7010 statement lines → 2628 ran → 1609 needed.
Every library file in the hand-pruned `confirmed_good` copy was also kept (no false cuts).
The extra keeps are mostly the container case above. Two bugs found and fixed on this run:
`cv2.imwrite` has no `__module__` (writers are now matched by identity), and scipy's
temp-dir probe files showed up as side outputs (writes deleted before exit are now dropped).

### Fixes from real use (2026-10-17)

Found by the makeup session on the work15 scan step (pruned copy failed to import):
- False cut: functions referenced only by a module-level table (`renderer.MODE`)
  were marked cut, and removing them broke `import renderer` (`NameError: _scr`).
  Fixed by the import-time rule above.
- Files that kept code imports were listed as "ran, fed nothing". Fixed: they're kept.

Found while fixing those:
- Tracer bug: frozen stdlib pseudo-files (`<frozen importlib._bootstrap>`) resolved
  under the project root and were recorded as project code. Fixed.

work15 render after the fixes: 56 keep · 2 ran-unused · 29 never ran; 2659 lines ran → 2320 needed.

Checked end to end by the makeup session (functions cut by AST, then re-run):
- work15 scan step, AFTER the fixes: 4 keep / 3 ran-unused / 277 needed → 7 keep / 0 ran-unused /
  356 needed. The copy with every "cut" function removed re-scans face 1 byte-identically.
- work17 C+2+4, BEFORE the fixes (not re-run since): 18 keep, 37 functions cut,
  11/11 sheets pixel-identical.

## Roadmap

1. Union of several runs (all faces), `--goal-return module:func`.
2. `--emit DIR`: write the pruned copy (files and functions first, then lines).
3. Verify: re-run the copy and diff the goal outputs (exact, or within a pixel tolerance).
4. Cross-run inputs: link a needed input file to the command that made it (`extract` → `render`).
5. Flag folding: inline argparse values that are fixed for this command.
6. Ablation: delete each "trim" line and confirm the goals don't change.
