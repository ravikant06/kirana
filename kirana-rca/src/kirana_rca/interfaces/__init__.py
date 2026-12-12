"""Ways in: the CLI now; the HTTP API (R5), the MCP server (R3) and Slack (R6) later.

Rules: interfaces only translate (arguments, HTTP, Slack events) into calls on the service layer.
No investigation logic lives here.
"""
