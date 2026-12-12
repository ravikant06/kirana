"""Alembic environment: runs migrations as kirana_rca, inside schema `rca`.

The version table lives in `rca` too, next to the tables it describes and away from Kirana's
flyway_schema_history and kirana-ai's alembic_version in `ai`.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from kirana_rca.core.settings import get_settings

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)


def run_migrations_online() -> None:
    engine = create_engine(get_settings().database_url.get_secret_value())
    with engine.connect() as connection:
        context.configure(connection=connection, version_table_schema="rca", target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations_online()
