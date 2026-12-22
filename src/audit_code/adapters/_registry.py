"""The single list of supported languages.

Each language is imported explicitly: no directory scanning or importlib by
name, so the wiring audit can see every language is reached, and removing a
line here is the only way a language drops out. Order is detection order.
"""

from audit_code.adapters._language import Language
from audit_code.adapters.cpp import hooks as cpp_hooks
from audit_code.adapters.cpp.adapter import CppAdapter
from audit_code.adapters.cpp.defgraph import DEF_GRAPH as CPP_DEF_GRAPH
from audit_code.adapters.cpp.gate import GATE as CPP_GATE
from audit_code.adapters.cpp.imports import IMPORTS as CPP_IMPORTS
from audit_code.adapters.cpp.spec import SPEC as CPP_SPEC
from audit_code.adapters.cpp.spec import load_ast_check as cpp_ast
from audit_code.adapters.cpp.tools import TOOLS as CPP_TOOLS
from audit_code.adapters.csharp.adapter import CsharpAdapter
from audit_code.adapters.csharp.defgraph import DEF_GRAPH as CSHARP_DEF_GRAPH
from audit_code.adapters.csharp.imports import IMPORTS as CSHARP_IMPORTS
from audit_code.adapters.csharp.spec import SPEC as CSHARP_SPEC
from audit_code.adapters.csharp.spec import load_ast_check as csharp_ast
from audit_code.adapters.csharp.tools import TOOLS as CSHARP_TOOLS
from audit_code.adapters.css.spec import SPEC as CSS_SPEC
from audit_code.adapters.dart.adapter import DartAdapter
from audit_code.adapters.dart.spec import SPEC as DART_SPEC
from audit_code.adapters.dart.tools import TOOLS as DART_TOOLS
from audit_code.adapters.elixir.adapter import ElixirAdapter
from audit_code.adapters.elixir.spec import SPEC as ELIXIR_SPEC
from audit_code.adapters.elixir.tools import TOOLS as ELIXIR_TOOLS
from audit_code.adapters.go.adapter import GoAdapter
from audit_code.adapters.go.defgraph import DEF_GRAPH as GO_DEF_GRAPH
from audit_code.adapters.go.imports import IMPORTS as GO_IMPORTS
from audit_code.adapters.go.spec import SPEC as GO_SPEC
from audit_code.adapters.go.spec import load_ast_check as go_ast
from audit_code.adapters.go.tools import TOOLS as GO_TOOLS
from audit_code.adapters.haskell.adapter import HaskellAdapter
from audit_code.adapters.haskell.spec import SPEC as HASKELL_SPEC
from audit_code.adapters.haskell.tools import TOOLS as HASKELL_TOOLS
from audit_code.adapters.html.adapter import HtmlAdapter
from audit_code.adapters.html.tools import TOOLS as HTML_TOOLS
from audit_code.adapters.java.adapter import JavaAdapter
from audit_code.adapters.java.defgraph import DEF_GRAPH as JAVA_DEF_GRAPH
from audit_code.adapters.java.imports import IMPORTS as JAVA_IMPORTS
from audit_code.adapters.java.spec import SPEC as JAVA_SPEC
from audit_code.adapters.java.spec import load_ast_check as java_ast
from audit_code.adapters.java.tools import TOOLS as JAVA_TOOLS
from audit_code.adapters.javascript.adapter import JavaScriptAdapter
from audit_code.adapters.javascript.defgraph import DEF_GRAPH as JAVASCRIPT_DEF_GRAPH
from audit_code.adapters.javascript.imports import IMPORTS as JAVASCRIPT_IMPORTS
from audit_code.adapters.javascript.spec import SPEC as JAVASCRIPT_SPEC
from audit_code.adapters.javascript.spec import load_ast_check as javascript_ast
from audit_code.adapters.javascript.tools import TOOLS as JAVASCRIPT_TOOLS
from audit_code.adapters.kotlin.adapter import KotlinAdapter
from audit_code.adapters.kotlin.defgraph import DEF_GRAPH as KOTLIN_DEF_GRAPH
from audit_code.adapters.kotlin.imports import IMPORTS as KOTLIN_IMPORTS
from audit_code.adapters.kotlin.spec import SPEC as KOTLIN_SPEC
from audit_code.adapters.kotlin.spec import load_ast_check as kotlin_ast
from audit_code.adapters.kotlin.tools import TOOLS as KOTLIN_TOOLS
from audit_code.adapters.lua.adapter import LuaAdapter
from audit_code.adapters.lua.spec import SPEC as LUA_SPEC
from audit_code.adapters.lua.tools import TOOLS as LUA_TOOLS
from audit_code.adapters.ocaml import hooks as ocaml_hooks
from audit_code.adapters.ocaml.adapter import OCamlAdapter
from audit_code.adapters.ocaml.bottleneck import BOTTLENECK as OCAML_BOTTLENECK
from audit_code.adapters.ocaml.defgraph import DEF_GRAPH as OCAML_DEF_GRAPH
from audit_code.adapters.ocaml.gate import GATE as OCAML_GATE
from audit_code.adapters.ocaml.imports import IMPORTS as OCAML_IMPORTS
from audit_code.adapters.ocaml.spec import SPEC as OCAML_SPEC
from audit_code.adapters.ocaml.spec import load_ast_check as ocaml_ast
from audit_code.adapters.ocaml.tools import TOOLS as OCAML_TOOLS
from audit_code.adapters.php.adapter import PhpAdapter
from audit_code.adapters.php.defgraph import DEF_GRAPH as PHP_DEF_GRAPH
from audit_code.adapters.php.imports import IMPORTS as PHP_IMPORTS
from audit_code.adapters.php.spec import SPEC as PHP_SPEC
from audit_code.adapters.php.spec import load_ast_check as php_ast
from audit_code.adapters.php.tools import TOOLS as PHP_TOOLS
from audit_code.adapters.python.adapter import PythonAdapter
from audit_code.adapters.python.defgraph import DEF_GRAPH as PYTHON_DEF_GRAPH
from audit_code.adapters.python.imports import IMPORTS as PYTHON_IMPORTS
from audit_code.adapters.python.tools import TOOLS as PYTHON_TOOLS
from audit_code.adapters.ruby.adapter import RubyAdapter
from audit_code.adapters.ruby.spec import SPEC as RUBY_SPEC
from audit_code.adapters.ruby.tools import TOOLS as RUBY_TOOLS
from audit_code.adapters.rust import hooks as rust_hooks
from audit_code.adapters.rust.adapter import RustAdapter
from audit_code.adapters.rust.defgraph import DEF_GRAPH as RUST_DEF_GRAPH
from audit_code.adapters.rust.gate import GATE as RUST_GATE
from audit_code.adapters.rust.imports import IMPORTS as RUST_IMPORTS
from audit_code.adapters.rust.spec import SPEC as RUST_SPEC
from audit_code.adapters.rust.spec import load_ast_check as rust_ast
from audit_code.adapters.rust.tools import TOOLS as RUST_TOOLS
from audit_code.adapters.scala.adapter import ScalaAdapter
from audit_code.adapters.scala.spec import SPEC as SCALA_SPEC
from audit_code.adapters.scala.tools import TOOLS as SCALA_TOOLS
from audit_code.adapters.sql.adapter import SqlAdapter
from audit_code.adapters.sql.spec import SPEC as SQL_SPEC
from audit_code.adapters.swift.adapter import SwiftAdapter
from audit_code.adapters.swift.defgraph import DEF_GRAPH as SWIFT_DEF_GRAPH
from audit_code.adapters.swift.imports import IMPORTS as SWIFT_IMPORTS
from audit_code.adapters.swift.spec import SPEC as SWIFT_SPEC
from audit_code.adapters.swift.spec import load_ast_check as swift_ast
from audit_code.adapters.swift.tools import TOOLS as SWIFT_TOOLS
from audit_code.adapters.yaml.spec import SPEC as YAML_SPEC
from audit_code.adapters.zig.adapter import ZigAdapter
from audit_code.adapters.zig.spec import SPEC as ZIG_SPEC
from audit_code.adapters.zig.tools import TOOLS as ZIG_TOOLS

LANGUAGES: tuple[Language, ...] = (
    Language(
        "python",
        PythonAdapter,
        imports=PYTHON_IMPORTS,
        def_graph=PYTHON_DEF_GRAPH,
        tools=PYTHON_TOOLS,
        packages=(
            "ruff",
            "bandit",
            "mypy",
            "black",
            "coverage",
        ),
    ),
    Language(
        "javascript",
        JavaScriptAdapter,
        spec=JAVASCRIPT_SPEC,
        aliases=("typescript",),
        load_ast=javascript_ast,
        imports=JAVASCRIPT_IMPORTS,
        def_graph=JAVASCRIPT_DEF_GRAPH,
        tools=JAVASCRIPT_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_javascript",
            "tree_sitter_typescript",
        ),
    ),
    Language(
        "java",
        JavaAdapter,
        spec=JAVA_SPEC,
        load_ast=java_ast,
        imports=JAVA_IMPORTS,
        def_graph=JAVA_DEF_GRAPH,
        tools=JAVA_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_java",
        ),
    ),
    Language(
        "go",
        GoAdapter,
        spec=GO_SPEC,
        load_ast=go_ast,
        imports=GO_IMPORTS,
        def_graph=GO_DEF_GRAPH,
        tools=GO_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_go",
        ),
    ),
    Language(
        "rust",
        RustAdapter,
        spec=RUST_SPEC,
        load_ast=rust_ast,
        imports=RUST_IMPORTS,
        def_graph=RUST_DEF_GRAPH,
        tools=RUST_TOOLS,
        gate=RUST_GATE,
        bottleneck=rust_hooks.BOTTLENECK,
        load_callgraph=rust_hooks.load_callgraph,
        parse_backtrace=rust_hooks.parse_backtrace,
        profile=rust_hooks.profile,
        packages=(
            "tree_sitter",
            "tree_sitter_rust",
        ),
    ),
    Language(
        "csharp",
        CsharpAdapter,
        spec=CSHARP_SPEC,
        load_ast=csharp_ast,
        imports=CSHARP_IMPORTS,
        def_graph=CSHARP_DEF_GRAPH,
        tools=CSHARP_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_c_sharp",
        ),
    ),
    Language(
        "cpp",
        CppAdapter,
        spec=CPP_SPEC,
        aliases=("c",),
        load_ast=cpp_ast,
        imports=CPP_IMPORTS,
        def_graph=CPP_DEF_GRAPH,
        tools=CPP_TOOLS,
        gate=CPP_GATE,
        load_callgraph=cpp_hooks.load_callgraph,
        parse_backtrace=cpp_hooks.parse_backtrace,
        profile=cpp_hooks.profile,
        packages=(
            "tree_sitter",
            "tree_sitter_cpp",
        ),
    ),
    Language("html", HtmlAdapter, tools=HTML_TOOLS),
    Language("sql", SqlAdapter, spec=SQL_SPEC, packages=("sqlfluff",)),
    Language(
        "kotlin",
        KotlinAdapter,
        spec=KOTLIN_SPEC,
        load_ast=kotlin_ast,
        imports=KOTLIN_IMPORTS,
        def_graph=KOTLIN_DEF_GRAPH,
        tools=KOTLIN_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_kotlin",
        ),
    ),
    Language(
        "swift",
        SwiftAdapter,
        spec=SWIFT_SPEC,
        load_ast=swift_ast,
        imports=SWIFT_IMPORTS,
        def_graph=SWIFT_DEF_GRAPH,
        tools=SWIFT_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_swift",
        ),
    ),
    Language(
        "php",
        PhpAdapter,
        spec=PHP_SPEC,
        load_ast=php_ast,
        imports=PHP_IMPORTS,
        def_graph=PHP_DEF_GRAPH,
        tools=PHP_TOOLS,
        packages=(
            "tree_sitter",
            "tree_sitter_php",
        ),
    ),
    Language("ruby", RubyAdapter, spec=RUBY_SPEC, tools=RUBY_TOOLS),
    Language("dart", DartAdapter, spec=DART_SPEC, tools=DART_TOOLS),
    Language("scala", ScalaAdapter, spec=SCALA_SPEC, tools=SCALA_TOOLS),
    Language("elixir", ElixirAdapter, spec=ELIXIR_SPEC, tools=ELIXIR_TOOLS),
    Language("zig", ZigAdapter, spec=ZIG_SPEC, tools=ZIG_TOOLS),
    Language("lua", LuaAdapter, spec=LUA_SPEC, tools=LUA_TOOLS),
    Language("haskell", HaskellAdapter, spec=HASKELL_SPEC, tools=HASKELL_TOOLS),
    Language(
        "ocaml",
        OCamlAdapter,
        spec=OCAML_SPEC,
        load_ast=ocaml_ast,
        tools=OCAML_TOOLS,
        gate=OCAML_GATE,
        bottleneck=OCAML_BOTTLENECK,
        load_callgraph=ocaml_hooks.load_callgraph,
        parse_backtrace=ocaml_hooks.parse_backtrace,
        profile=ocaml_hooks.profile,
        imports=OCAML_IMPORTS,
        def_graph=OCAML_DEF_GRAPH,
        packages=(
            "tree_sitter",
            "tree_sitter_ocaml",
        ),
    ),
    # Spec only: scanned by the polyglot engine, no adapter of their own.
    Language("css", spec=CSS_SPEC),
    Language("yaml", spec=YAML_SPEC),
)
