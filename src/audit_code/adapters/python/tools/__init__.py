"""Python tools; names are the module names users select and must stay stable.

Bandit is opt-in (``--bandit``): ruff's S rules already cover its checks in
the quality gate, so it is not run just because Python was detected.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.python.tools import bandit

TOOLS = (Tool("bandit", "Bandit security scan", bandit, auto=False),)
