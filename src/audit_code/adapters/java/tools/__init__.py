"""Java tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.java.tools import checkstyle, pmd

TOOLS = (
    Tool("checkstyle", "Checkstyle", checkstyle),
    Tool("pmd", "PMD", pmd),
)
