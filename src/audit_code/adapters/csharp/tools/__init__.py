"""C# tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.csharp.tools import dotnet_format

TOOLS = (Tool("dotnet-format", "dotnet format", dotnet_format),)
