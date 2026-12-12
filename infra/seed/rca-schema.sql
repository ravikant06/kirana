-- RCA agent (kirana-rca/): its own schema and login role.
--
--   docker exec -i kirana-postgres-1 psql -U kirana -d kirana < infra/seed/rca-schema.sql
--
-- Safe to run more than once. Creates only the empty schema; the tables inside it belong to
-- kirana-rca's Alembic migrations (kirana-rca/migrations), not to Kirana's Flyway.
--
-- Ownership rule (same as kirana_ai in ai-schema.sql): the agent shares this Postgres instance but
-- not the shop's data. kirana_rca owns schema `rca` and has no privileges on `public` or `ai`.
-- The agent learns about the shop through its evidence tools (logs, metrics, traces, Kubernetes),
-- never by reading the shop's tables.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'kirana_rca') THEN
        -- Local-development password, same convention as kirana and kirana_ai.
        CREATE ROLE kirana_rca LOGIN PASSWORD 'kirana_rca';
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS rca AUTHORIZATION kirana_rca;

-- Unqualified table names resolve to `rca`, and only to `rca`.
ALTER ROLE kirana_rca SET search_path = rca;

-- USAGE on `public` was already revoked from PUBLIC by ai-schema.sql; repeat it here so this
-- script is correct on its own too (a no-op when already done).
REVOKE ALL ON SCHEMA public FROM PUBLIC;
