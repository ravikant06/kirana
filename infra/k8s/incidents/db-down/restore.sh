#!/usr/bin/env bash
docker start kirana-postgres-1 >/dev/null
until docker exec kirana-postgres-1 pg_isready -U kirana >/dev/null 2>&1; do sleep 2; done
