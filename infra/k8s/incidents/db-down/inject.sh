#!/usr/bin/env bash
# The database stops (a managed-DB outage, simulated by stopping compose's Postgres).
docker stop kirana-postgres-1 >/dev/null
