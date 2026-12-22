"""C and C++ in the cross-file call graph (adapters/cpp/callgraph.py).

T1 anchor: "callgraph" — overloads, virtual calls and internal
linkage resolve; sanitizer, gdb and Valgrind stacks map to frames.
"""

from audit_code.engines.callgraph import CallGraph, parse_traceback


def _project(tmp_path):
    def w(rel, text):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    w(
        "include/shape.h",
        """#pragma once
#include <memory>
namespace geo {
class Shape { public: virtual ~Shape() = default; virtual double area() const = 0; double twice() const { return area() * 2; } };
class Circle : public Shape { public: explicit Circle(double r); double area() const override; static Circle unit(); Circle grow(double k) const; private: double r_; };
struct Holder { std::unique_ptr<Shape> s; Circle c; double go() { return s->area() + c.grow(2).area(); } };
template <typename T> T clampv(T x) { return x < 0 ? 0 : x; }
}
""",
    )
    w(
        "src/shape.cpp",
        """#include "shape.h"
namespace { double sq(double x) { return x * x; } }
namespace geo {
Circle::Circle(double r) : r_(clampv(r)) {}
double Circle::area() const { return 3.14 * sq(r_); }
Circle Circle::unit() { return Circle(1.0); }
Circle Circle::grow(double k) const { return Circle(r_ * k); }
}
""",
    )
    w(
        "src/main.cpp",
        """#include <vector>
#include "shape.h"
using namespace geo;
static int sq(int x) { return x; }
void over(int a) {}
void over(int a, int b) {}
void cb(int) {}
void each(void (*f)(int)) { f(1); }
double total(const Shape& s) { return s.area(); }
int main(int argc, char** argv) {
  Circle c(2.0); auto u = std::make_unique<Circle>(1.0); auto* p = new geo::Circle(3);
  std::vector<Circle> v; for (const auto& x : v) x.area();
  over(1); over(1, 2); each(cb); each(&cb); sq(3); total(c); u->grow(1); p->twice(); Circle::unit().area(); geo::clampv<int>(3);
  auto lam = [&](int z) { over(z); }; lam(1);
  return 0;
}
""",
    )
    w(
        "tests/t.cpp",
        """#include "shape.h"
TEST(ShapeT, Area) { geo::Circle c{1.0}; EXPECT_EQ(c.area(), 3.14); }
""",
    )
    w(
        "c/a.c",
        "struct pt { int x; };\nstatic int helper(struct pt *p) { return p->x; }\nint api(void) { struct pt q; return helper(&q); }\n",
    )
    return CallGraph(tmp_path).build()


def _levels(g):
    """``{(source, target, type): level}``"""
    return {key: edge[0] for key, edge in g.edges.items()}


def test_header_and_source_share_names(tmp_path):
    g = _project(tmp_path)
    assert {"shape", "shape.h", "shape.Circle.area"} <= set(g.nodes)
    assert g.nodes["shape.Circle.area"].mod.rel == "src/shape.cpp"
    assert g.nodes["shape.Shape.area"].mod.rel == "include/shape.h"  # = 0


def test_lookup_overloads_and_linkage(tmp_path):
    edges = _levels(_project(tmp_path))
    for source, target in (
        ("main.main", "main.over"),  # over(1)
        ("main.main", "main.over@6"),  # over(1, 2)
        ("main.main", "main.sq"),  # its own static sq ...
        ("shape.Circle.area", "shape.sq"),  # ... and the anonymous one
        ("main.main", "shape.clampv"),  # geo::clampv<int>(3)
        ("main.main", "shape.Circle.unit"),  # using namespace geo
        ("c.a.api", "c.a.helper"),
    ):
        assert edges[(source, target, "calls")] == 1, (source, target)
    assert ("main.main", "shape.sq", "calls") not in edges


def test_receivers_and_virtual_calls(tmp_path):
    edges = _levels(_project(tmp_path))
    assert edges[("main.main", "shape.Circle.area", "calls")] == 1  # vector element
    assert edges[("main.main", "shape.Circle.grow", "calls")] == 1  # make_unique
    assert edges[("main.main", "shape.Shape.twice", "calls")] == 1  # from the base
    assert edges[("main.total", "shape.Shape.area", "calls")] == 1
    assert edges[("main.total", "shape.Circle.area", "calls")] == 2  # an override


def test_construction_and_references(tmp_path):
    edges = _levels(_project(tmp_path))
    assert edges[("shape.Circle.unit", "shape.Circle", "instantiates")] == 1
    assert edges[("shape.Circle.unit", "shape.Circle.Circle", "calls")] == 1
    assert edges[("c.a.api", "c.a.pt", "instantiates")] == 1
    assert edges[("main.main", "main.cb", "references")] == 1
    assert ("tests.t.ShapeT_Area", "shape.Circle.area", "calls") in edges


_ASAN = """==1==ERROR: AddressSanitizer: heap-use-after-free
    #0 0x4f2a in geo::Box<int, std::a>::get(int) const /w/src/a.cpp:12:5
    #1 0x4f2b in main /w/src/main.cpp:3:1
    #2 0x7f in __libc_start_main (/lib/libc.so+0x1)

freed by thread T0 here:
    #0 0x4f2a in operator delete(void*) /x/asan.cpp:1:5
    #1 0x4f2a in other /w/src/a.cpp:99:5
"""
_GDB = """Program received signal SIGSEGV
#0  inner (p=0x0) at src/a.cpp:3
3   return *p;
(gdb) bt
#0  inner (p=0x0) at src/a.cpp:3
#1  0x00005555 in ns::outer (x=std::vector of length 1) at src/a.cpp:9
#2  0x00005556 in main () at src/main.cpp:4
"""
_VALGRIND = """==12== Invalid read of size 4
==12==    at 0x1091: inner(int*) (a.cpp:3)
==12==    by 0x1092: main (main.cpp:4)
==12==  Address 0x0"""


def test_sanitizer_stack_is_the_crash_not_the_free():
    assert parse_traceback(_ASAN) == [
        ("/w/src/main.cpp", 3, "main"),
        ("/w/src/a.cpp", 12, "get"),
    ]


def test_gdb_and_valgrind_stacks():
    assert parse_traceback(_GDB) == [
        ("src/main.cpp", 4, "main"),
        ("src/a.cpp", 9, "outer"),
        ("src/a.cpp", 3, "inner"),
    ]
    assert parse_traceback(_VALGRIND) == [
        ("main.cpp", 4, "main"),
        ("a.cpp", 3, "inner"),
    ]
