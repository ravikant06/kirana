"""Postgres access: the investigations repository, LangGraph's checkpointer and store.

Rules: everything lives in schema `rca`, reached as role kirana_rca. Schema changes are Alembic
migrations (kirana-rca/migrations), never ad-hoc DDL. Built in R1.
"""
