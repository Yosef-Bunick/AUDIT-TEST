"""The single list of supported languages.

Each language is imported explicitly: no directory scanning or importlib by
name, so the wiring audit can see every language is reached, and removing a
line here is the only way a language drops out. Order is detection order.
"""

from audit_code.adapters._language import Language
from audit_code.adapters.cpp.adapter import CppAdapter
from audit_code.adapters.csharp.adapter import CsharpAdapter
from audit_code.adapters.dart.adapter import DartAdapter
from audit_code.adapters.elixir.adapter import ElixirAdapter
from audit_code.adapters.go.adapter import GoAdapter
from audit_code.adapters.haskell.adapter import HaskellAdapter
from audit_code.adapters.html.adapter import HtmlAdapter
from audit_code.adapters.java.adapter import JavaAdapter
from audit_code.adapters.javascript.adapter import JavaScriptAdapter
from audit_code.adapters.kotlin.adapter import KotlinAdapter
from audit_code.adapters.lua.adapter import LuaAdapter
from audit_code.adapters.ocaml.adapter import OCamlAdapter
from audit_code.adapters.php.adapter import PhpAdapter
from audit_code.adapters.python.adapter import PythonAdapter
from audit_code.adapters.ruby.adapter import RubyAdapter
from audit_code.adapters.rust.adapter import RustAdapter
from audit_code.adapters.scala.adapter import ScalaAdapter
from audit_code.adapters.sql.adapter import SqlAdapter
from audit_code.adapters.swift.adapter import SwiftAdapter
from audit_code.adapters.zig.adapter import ZigAdapter

LANGUAGES: tuple[Language, ...] = (
    Language("python", PythonAdapter),
    Language("javascript", JavaScriptAdapter),
    Language("java", JavaAdapter),
    Language("go", GoAdapter),
    Language("rust", RustAdapter),
    Language("csharp", CsharpAdapter),
    Language("cpp", CppAdapter),
    Language("html", HtmlAdapter),
    Language("sql", SqlAdapter),
    Language("kotlin", KotlinAdapter),
    Language("swift", SwiftAdapter),
    Language("php", PhpAdapter),
    Language("ruby", RubyAdapter),
    Language("dart", DartAdapter),
    Language("scala", ScalaAdapter),
    Language("elixir", ElixirAdapter),
    Language("zig", ZigAdapter),
    Language("lua", LuaAdapter),
    Language("haskell", HaskellAdapter),
    Language("ocaml", OCamlAdapter),
)
