# ruff: noqa: S101
import sys
import tempfile

sys.path.insert(0, "/mnt/c/AI/audit/src")
from pathlib import Path

from audit_code.engines.graph import build_graph


def test_kotlin_graph():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        j = root / "src/main/kotlin/com/f"
        j.mkdir(parents=True)
        (j / "A.kt").write_text("package com.f\nimport com.f.B\n")
        (j / "B.kt").write_text("package com.f\n")
        g, _ = build_graph(root)
        assert any("B.kt" in k for k in g.get("src/main/kotlin/com/f/A.kt", set()))


def test_swift_graph():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "App.swift").write_text("import Utils\n")
        (root / "Utils.swift").write_text("struct Utils {}\n")
        g, _ = build_graph(root)
        assert "Utils.swift" in g.get("App.swift", set())


def test_ocaml_graph():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "lib").mkdir()
        (root / "bin").mkdir()
        (root / "_build" / "default" / "lib").mkdir(parents=True)
        (root / "lib" / "parser.ml").write_text(
            'let p = Lexer.token\n(* Ghost.x *)\nlet s = "Fake.y"\n'
            'external f : int -> int = "c_f"\n'
        )
        (root / "lib" / "lexer.ml").write_text("open Printf\nlet token = 1\n")
        (root / "lib" / "lexer.mli").write_text("val token : int\n")
        (root / "lib" / "ghost.ml").write_text("")
        (root / "lib" / "fake.ml").write_text("")
        (root / "bin" / "main.ml").write_text("module P = Parser\n")
        (root / "_build" / "default" / "lib" / "lexer.ml").write_text("")
        g, edges = build_graph(root)
        # comment/string mentions are not uses; .ml wins over its .mli
        assert "lib/lexer.ml" in g["lib/parser.ml"]
        assert not {"lib/ghost.ml", "lib/fake.ml"} & g["lib/parser.ml"]
        assert edges[("lib/parser.ml", "[ocaml→c]")] == "ffi"
        assert g["bin/main.ml"] == {"lib/parser.ml"}
        assert not any(k.startswith("_build") for k in g)


def test_php_graph():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "index.php").write_text("<?php require './lib/db.php';\n")
        (root / "lib").mkdir()
        (root / "lib" / "db.php").write_text("<?php\n")
        g, _ = build_graph(root)
        assert "lib/db.php" in g.get("index.php", set())
