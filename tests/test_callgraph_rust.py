"""Rust in the cross-file call graph (adapters/rust/callgraph.py).

T1 anchor: "callgraph" — paths, trait calls and macro arguments
resolve; panics map to frames.
"""

from audit_code.engines.callgraph import (
    CallGraph,
    load_config,
    localize,
    parse_traceback,
)


def _project(tmp_path):
    def w(rel, text):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    w("Cargo.toml", '[package]\nname="demo-x"\n')
    w(
        "src/lib.rs",
        """pub mod util; pub mod shape;
pub use util::clamp as limit;
use shape::{Shape, Circle};
use util::*;
pub fn total(s: &dyn Shape, c: Circle) -> f64 { s.area() + c.area() + c.scaled(2.0).area() }
pub fn made() -> f64 { let c = Circle::new(1.0); let b = Box::new(Circle { r: 2.0 }); c.area(); helper(3); b.scaled(1.0); 0.0 }
pub fn mapped(v: Vec<i32>) -> Vec<i32> { fn inner(x: i32) -> i32 { clamp(x) } v.into_iter().map(inner).map(util::clamp).collect() }
#[cfg(test)] mod tests { use super::*; #[test] fn t() { assert_eq!(limit(1), 1); assert!(total(&Circle::new(1.0), mk()) > 0.0); let c = mk(); assert!(c.area() > 0.0); } fn mk() -> Circle { Circle::new(1.0) } }
""",
    )
    w(
        "src/util.rs",
        "pub fn clamp(x: i32) -> i32 { helper(x) }\npub fn helper(x: i32) -> i32 { x }\n",
    )
    w(
        "src/shape.rs",
        """pub trait Shape { fn area(&self) -> f64; fn dbl(&self) -> f64 { self.area() * 2.0 } }
pub struct Circle { pub r: f64 }
pub struct Holder { c: Option<Circle> }
impl Circle { pub fn new(r: f64) -> Self { Self { r } } pub fn scaled(&self, k: f64) -> Circle { Circle::new(self.r * k) } }
impl Shape for Circle { fn area(&self) -> f64 { crate::util::helper(1) as f64 } }
impl Holder { fn go(&self) -> f64 { self.c.as_ref().unwrap().dbl() } }
""",
    )
    w(
        "src/main.rs",
        "use demo_x::{total, shape::Circle};\nfn main() { total(&Circle::new(1.0), Circle::new(2.0)); std::process::exit(0) }\n",
    )
    w("tests/it.rs", "#[test] fn it() { demo_x::util::clamp(1); }\n")
    return CallGraph(tmp_path).build()


def _levels(g):
    """``{(source, target, type): level}``"""
    return {key: edge[0] for key, edge in g.edges.items()}


def test_paths_globs_reexports_and_crate_names(tmp_path):
    edges = _levels(_project(tmp_path))
    for source, target in (
        ("util.clamp", "util.helper"),  # same module
        ("lib.made", "util.helper"),  # use util::*
        ("lib.tests.t", "util.clamp"),  # `limit`, a re-export under another name
        ("main.main", "lib.total"),  # the crate by its name, demo-x -> demo_x
        ("tests.it.it", "util.clamp"),
        ("shape.Circle.area", "util.helper"),  # crate::util::helper
    ):
        assert edges[(source, target, "calls")] == 1, (source, target)


def test_methods_resolve_through_types(tmp_path):
    edges = _levels(_project(tmp_path))
    assert edges[("lib.made", "shape.Circle.scaled", "calls")] == 1  # Box::new(..)
    assert edges[("shape.Holder.go", "shape.Shape.dbl", "calls")] == 1  # Option field
    assert edges[("lib.total", "shape.Shape.area", "calls")] == 1  # &dyn Shape
    assert edges[("shape.Shape.dbl", "shape.Circle.area", "calls")] == 2  # an impl
    assert edges[("lib.made", "shape.Circle", "instantiates")] == 1


def test_macros_references_and_nested_functions(tmp_path):
    edges = _levels(_project(tmp_path))
    assert edges[("lib.tests.t", "lib.tests.mk", "calls")] == 1  # inside assert!
    assert edges[("lib.mapped", "util.clamp", "references")] == 1  # .map(util::clamp)
    assert edges[("lib.mapped.inner", "util.clamp", "calls")] == 1


def test_modules_that_glob_each_other_terminate(tmp_path):
    """rayon took 46 s before name lookups were remembered."""
    names = [f"m{i}" for i in range(12)]
    src = tmp_path / "src"
    src.mkdir()
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n', encoding="utf-8")
    uses = "".join(f"pub use crate::{n}::*;\n" for n in names)
    (src / "lib.rs").write_text(
        "".join(f"pub mod {n};\n" for n in names) + uses, encoding="utf-8"
    )
    for n in names:
        (src / f"{n}.rs").write_text(
            f"{uses}use super::*;\nfn f_{n}() {{ nowhere(); target(); }}\n",
            encoding="utf-8",
        )
    (src / "m11.rs").write_text("pub fn target() {}\n", encoding="utf-8")
    edges = _levels(CallGraph(tmp_path).build())
    assert edges[("m0.f_m0", "m11.target", "calls")] == 1


_PANIC = """thread 'main' (17660) panicked at src/shape.rs:4:85:
boom
stack backtrace:
   0: std::panicking::panic_handler
             at /rustc/5980/library/std/src/panicking.rs:689
   1: demo_x::shape::Circle::scaled::closure$0
             at ./src/shape.rs:4
   2: demo_x::shape::Circle::scaled<i32>::h0123456789abcdef
             at ./src/shape.rs:4:85
   3: demo_x::total
             at ./src/lib.rs:5:1
"""


def test_panic_backtrace_maps_to_nodes(tmp_path):
    frames = parse_traceback(_PANIC)
    assert frames == [
        ("./src/lib.rs", 5, "total"),
        ("./src/shape.rs", 4, "scaled"),
        ("./src/shape.rs", 4, "scaled"),
    ]
    g = _project(tmp_path)
    top = localize(g, load_config(tmp_path), frames=frames)["top"]
    assert top[0]["id"] == "shape.Circle.scaled"


def test_panic_without_a_backtrace_gives_the_site():
    new = "thread 'x' panicked at src/lib.rs:6:3:\nboom\n"
    old = "thread 'x' panicked at 'boom', src/lib.rs:6:3\n"
    assert parse_traceback(new) == parse_traceback(old) == [("src/lib.rs", 6, "")]
