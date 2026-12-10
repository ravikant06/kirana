-- K10 (D94): per-statement time and call counts, read by postgres-exporter (Prometheus), so a busy
-- database can say WHICH statements are using it. The library is already loaded by compose
-- (shared_preload_libraries); this creates the view in this database. No table changes.
-- (Where the library isn't loaded, e.g. Testcontainers, the extension still installs; its view
-- just can't be queried, and nothing in the app queries it.)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
