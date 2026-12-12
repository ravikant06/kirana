"""The tools package: the read-only evidence tools, shared by the agent and the MCP server.

Rules (checked by tests/unit/test_import_rules.py):
- Must not import langchain, langgraph or mcp. The agent and the MCP server wrap these tools;
  the tools never know who calls them.
- Every tool reads; nothing here changes the cluster or the data.
- Every output passes through secret redaction and a size limit before it is returned.
- Data sources (Loki, Prometheus, Tempo, Kubernetes, Git) are reached only through the interfaces
  in tools/sources, so a Google Cloud adapter can replace a local one without touching a tool.

Built in R1.
"""
