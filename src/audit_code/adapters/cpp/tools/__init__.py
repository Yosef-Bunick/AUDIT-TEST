"""C/C++ tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.cpp.tools import clang_tidy, cpp_coverage, cppcheck

TOOLS = (
    Tool("clang-tidy", "clang-tidy", clang_tidy),
    Tool("cppcheck", "cppcheck", cppcheck),
    # compiles the whole project: only when asked for by name
    Tool("cpp-coverage", "C/C++ functions never run (gcov)", cpp_coverage, auto=False),
)
