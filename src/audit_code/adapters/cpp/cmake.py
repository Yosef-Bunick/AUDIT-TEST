"""Building and testing a C/C++ project with CMake and CTest.

Other build systems have no common way to say "build it and run its tests",
so without a CMakeLists.txt nothing here can run and the caller says so.
Builds always go to a directory outside the source tree.
"""

import os
import re
from pathlib import Path

from audit_code.adapters.base import which

COVERAGE_FLAGS = "--coverage -O0"
_COMPILER = re.compile(r'set\(CMAKE_(?:C|CXX)_COMPILER(_ID)? "([^"]+)"\)')
_NO_TESTS = "No tests were found"


def project_dir(root: Path, rel: str) -> Path | None:
    """The outermost directory with a CMakeLists.txt above the file *rel*."""
    found = None
    here = (root / rel).parent
    while True:
        if (here / "CMakeLists.txt").is_file():
            found = here
        if here == root or here == here.parent:
            return found
        here = here.parent


class CMakeBuild:
    """One project configured into one build directory.

    *run(cmd, cwd, timeout, env)* → ``(rc, output)``.
    """

    def __init__(self, source: Path, binary: Path, run, timeout: int):
        self.source, self.binary = source, binary
        self._run, self._timeout = run, timeout

    def _tool(self, name: str) -> str:
        return which(name) or name

    def configure(self, coverage: bool = False) -> tuple[int, str]:
        self.binary.mkdir(parents=True, exist_ok=True)
        env = None
        if coverage:
            env = dict(os.environ)
            for var in ("CFLAGS", "CXXFLAGS", "LDFLAGS"):
                env[var] = f"{env.get(var, '')} {COVERAGE_FLAGS}".strip()
        cmd = [
            self._tool("cmake"),
            "-S",
            str(self.source),
            "-B",
            str(self.binary),
            "-DCMAKE_BUILD_TYPE=Debug",
            "-DBUILD_TESTING=ON",
        ]
        return self._run(cmd, self.source, self._timeout, env)

    def build(self, timeout: int | None = None) -> tuple[int, str]:
        # A fixed job count: a bare --parallel means "no limit" to make.
        cmd = [self._tool("cmake"), "--build", str(self.binary)]
        cmd += ["--config", "Debug", "--parallel", str(os.cpu_count() or 1)]
        return self._run(cmd, self.source, timeout or self._timeout, None)

    def test(self, timeout: int | None = None) -> tuple[int, str]:
        # Without --no-tests=error an empty suite would count as a pass.
        cmd = [self._tool("ctest"), "-C", "Debug", "--no-tests=error"]
        cmd.append("--output-on-failure")
        return self._run(cmd, self.binary, timeout or self._timeout, None)

    def prove(self, coverage: bool = False) -> str:
        """Configure, build and test: "" when all pass, else what failed."""
        for step, action in (
            ("cmake configure", lambda: self.configure(coverage)),
            ("build", self.build),
            ("ctest", self.test),
        ):
            rc, out = action()
            if rc != 0:
                if _NO_TESTS in out:
                    return "ctest found no tests (add_test / enable_testing)"
                return f"{step} failed (exit {rc}): {_reason(out)}"
        return ""

    def compiler(self) -> tuple[str, str]:
        """``(id, path)`` of the compiler CMake chose, C++ before C."""
        found: dict[str, str] = {}
        for lang in ("CXX", "C"):
            for info in sorted(
                self.binary.glob(f"CMakeFiles/*/CMake{lang}Compiler.cmake")
            ):
                text = info.read_text(encoding="utf-8", errors="replace")
                for is_id, value in _COMPILER.findall(text):
                    found.setdefault("id" if is_id else "path", value)
            if "id" in found:
                break
        return found.get("id", ""), found.get("path", "")


def _reason(output: str) -> str:
    """The first line that names an error, else the last line."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for line in lines:
        if re.search(r"\berror\b|\*\*\*Failed|CMake Error", line, re.I):
            return line[:200]
    return lines[-1][:200] if lines else "no output"
