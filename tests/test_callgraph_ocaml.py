"""OCaml in the cross-file call graph (adapters/ocaml/callgraph.py).

T1 anchor: "callgraph" — CallGraph builds OCaml nodes/edges via tree-sitter;
parse_traceback reads OCaml backtraces.
"""

from audit_code.engines.callgraph import (
    CallGraph,
    load_config,
    localize,
    parse_traceback,
)


def _proj(tmp_path):
    (tmp_path / "util.ml").write_text(
        "let clamp x = if x < 0 then 0 else x\n"
        "module Str = struct\n  let trim s = String.trim s\nend\n"
        "module Generic = struct let host h = h end\n"
        "module Http = struct include Generic end\n",
        encoding="utf-8",
    )
    (tmp_path / "alias.ml").write_text(
        "module U = Util\nlet clamp_alias = Util.clamp\n", encoding="utf-8"
    )
    (tmp_path / "main.ml").write_text(
        "open Util\n"
        "let normalize xs =\n"
        "  let fix x = clamp x in\n"
        "  List.map fix xs\n"
        "let show s = Util.Str.trim s\n"
        "let local s = Str.(trim s)\n"
        "let opened s = let open Util.Str in trim s\n"
        "let via_alias x = Alias.clamp_alias x\n"
        "let via_mod_alias x = Alias.U.clamp x\n"
        "let included h = Util.Http.host h\n"
        "let shadow clamp = clamp 1\n"
        "let run () = print_endline (show (string_of_int (List.length (normalize [1]))))\n"
        "let () = run ()\n",
        encoding="utf-8",
    )
    return CallGraph(tmp_path).build()


def _edges(g, etype="calls"):
    return {(s, t) for (s, t, ty) in g.edges if ty == etype}


def test_ocaml_nodes(tmp_path):
    g = _proj(tmp_path)
    assert {"Main", "Main.normalize", "Main.normalize.fix", "Util.Str.trim"} <= set(
        g.nodes
    )
    assert g.nodes["Util.Str"].kind == "module"
    assert g.nodes["Main.normalize.fix"].kind == "function"


def test_ocaml_call_resolution(tmp_path):
    calls = _edges(g := _proj(tmp_path))
    assert ("Main.normalize.fix", "Util.clamp") in calls  # via `open Util`
    assert ("Main.show", "Util.Str.trim") in calls  # qualified
    assert ("Main.local", "Util.Str.trim") in calls  # M.( … )
    assert ("Main.opened", "Util.Str.trim") in calls  # let open … in
    assert ("Main.via_alias", "Util.clamp") in calls  # let f = M.g
    assert ("Main.via_mod_alias", "Util.clamp") in calls  # module U = Util
    assert ("Main.included", "Util.Generic.host") in calls  # include
    assert ("Main", "Main.run") in calls  # top-level `let () = run ()`
    assert not any(s == "Main.shadow" for s, _ in calls)  # param shadows clamp
    assert ("Main.normalize", "Main.normalize.fix") in _edges(g, "references")
    assert g.stats["external"] >= 2  # List.map, String.trim


def test_ocaml_find_by_file_line(tmp_path):
    g = _proj(tmp_path)
    assert g.find("main.ml:3") == ["Main.normalize.fix"]
    assert g.find("trim") == ["Util.Str.trim"]


def test_ocaml_backtrace_localizes_raise_site(tmp_path):
    g = _proj(tmp_path)
    tb = (
        "Fatal error: exception Not_found\n"
        'Raised at Stdlib__List.find in file "list.ml", line 220, characters 1-2\n'
        'Called from Main.normalize.fix in file "main.ml", line 3, characters 2-9\n'
        'Called from Main.run in file "main.ml", line 12, characters 2-9\n'
    )
    frames = parse_traceback(tb)
    assert frames[0] == ("main.ml", 12, "run")  # outermost first
    assert frames[-1] == ("list.ml", 220, "find")
    res = localize(g, load_config(tmp_path), frames=frames, symbols=[], issue="")
    assert res["top"][0]["id"] == "Main.normalize.fix"
