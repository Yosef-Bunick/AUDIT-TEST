"""Integration dispatch — maps module names to integration run() functions.

Tools that belong to one language live in ``adapters/<lang>/tools/`` and
come in through the language registry; this folder keeps the rest.
"""

from audit_code.adapters._registry import LANGUAGES
from audit_code.integrations import (
    bandit,
    megalinter,
    semgrep,
)

INTEGRATIONS = {
    "bandit": bandit,
    "megalinter": megalinter,
    "semgrep": semgrep,
}
for _lang in LANGUAGES:
    for _tool in _lang.tools:
        INTEGRATIONS[_tool.name] = _tool.module
