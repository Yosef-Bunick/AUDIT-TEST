"""HTML/CSS tools run when the language is detected; names and labels
are the module names users select and must stay stable.

Stylelint lints CSS; it runs with HTML because only the HTML adapter
detects web projects (CSS has a polyglot spec but no adapter).
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.html.tools import htmlhint, stylelint

TOOLS = (
    Tool("htmlhint", "HTMLHint", htmlhint),
    Tool("stylelint", "Stylelint", stylelint),
)
