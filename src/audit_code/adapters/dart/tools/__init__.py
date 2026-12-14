"""Dart tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.dart.tools import dart_analyze

TOOLS = (Tool("dart-analyze", "dart analyze", dart_analyze),)
