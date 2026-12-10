#!/usr/bin/env bash
kubectl -n external delete job sales-report --ignore-not-found --wait=true >/dev/null
# Deleting the pod closes its connections; cancel anything still running, just in case.
docker exec kirana-postgres-1 psql -U kirana -d kirana -Atc \
  "select pg_cancel_backend(pid) from pg_stat_activity where application_name = 'sales-report'" >/dev/null
