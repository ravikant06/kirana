"""The investigation service: the single entry point (start, get, cancel, stream).

Rules: every investigation is recorded (persistence); the CLI, API, MCP server and Slack all go
through here, never straight to the agent. Built in R1.
"""
