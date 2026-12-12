"""The agent: a LangGraph graph whose nodes use LangChain models and the tools package.

Rules: the only package that imports langchain / langgraph. It never talks to a data source
directly, only through tools. Built in R1.
"""
