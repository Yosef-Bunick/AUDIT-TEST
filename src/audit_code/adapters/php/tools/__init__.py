"""PHP tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.php.tools import phpstan

TOOLS = (Tool("phpstan", "PHPStan", phpstan),)
