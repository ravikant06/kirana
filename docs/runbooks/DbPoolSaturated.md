# DbPoolSaturated

**Means:** on a backend pod, requests have been waiting for a database connection (Hikari pool,
`hikaricp_connections_pending > 0`) for 2 min. Every connection is busy. Normal: 0 waiting.
**Users feel:** everything that touches the database is slow, then times out with 500s. **Page.**

## Check

1. Which pods; in use vs size (dashboard "DB connections in use / waiting"):
   ```bash
   infra/k8s/promq 'max by (pod) (hikaricp_connections_active)'
   infra/k8s/promq 'max by (pod) (hikaricp_connections_max)'
   ```
2. Why are connections held so long? Traces: long `connection` spans with few `query` spans inside
   = a transaction holding a connection while doing something slow (an HTTP call inside a
   transaction); long `query` spans = slow SQL. Tempo `{ name = "query" && duration > 500ms }`.
3. Postgres itself (postgres-exporter): is it up, how busy, and which statements use the time?
   ```bash
   infra/k8s/promq 'max(pg_up)'
   infra/k8s/promq 'sum by (state) (pg_stat_activity_count{datname="kirana"})'
   infra/k8s/promq 'topk(3, rate(pg_stat_statements_seconds_total{datname="kirana"}[5m]) * on (queryid) group_left(query) max by (queryid, query) (pg_stat_statements_query_id))'
   ```
   A statement that isn't the shop's (a report, an import: check `application_name`) at the top =
   someone else is using the database. Or directly: `docker exec kirana-postgres-1 psql -U kirana -c "select state, wait_event_type, count(*) from pg_stat_activity group by 1,2"`;
   locks: `... -c "select pid, now()-query_start as age, left(query,80) from pg_stat_activity where state <> 'idle' order by age desc limit 10"`.
4. More traffic than usual? `sum(rate(http_server_requests_seconds_count{application="kirana-backend"}[5m]))`.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Slow query / missing index | long `query` spans with the same SQL | the query (EXPLAIN); short term: undo the deploy that added it |
| Lock contention | many `active` with `wait_event_type = Lock` | find the blocker in pg_stat_activity; it's usually one long transaction |
| Postgres down or slow | connection errors in logs; container stopped | `docker compose -f infra/docker-compose.yml up -d postgres` |
| Another workload on the database (report, import, batch job) | top statements by time aren't the shop's; a new Job in `kubectl get jobs -A` | stop or move the job (read replica, off-hours, statement timeout) |
| Traffic spike | requests/s far above the baseline | scale backend-web only if Postgres has headroom (more pods = more connections) |

## Related

Catalog: `postgres` (used by backend-web, backend-worker, kirana-ai). Leads to BackendLatencyHigh,
then BackendErrorRateHigh.
