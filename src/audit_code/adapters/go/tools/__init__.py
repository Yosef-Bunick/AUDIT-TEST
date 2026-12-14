"""Go tools run when the language is detected; names and labels
are the module names users select and must stay stable.
"""

from audit_code.adapters._language import Tool
from audit_code.adapters.go.tools import go_vet, golangci_lint

TOOLS = (
    Tool("go-vet", "go vet", go_vet),
    Tool("golangci-lint", "golangci-lint", golangci_lint),
)
