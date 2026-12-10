#!/usr/bin/env bash
# Hide the product (soft delete, D8); the bug stays in the code, latent again.
docker exec kirana-postgres-1 psql -U kirana -d kirana -Atc "UPDATE products SET deleted_at = now() WHERE id = 900001" >/dev/null
docker exec kirana-redis-1 sh -c "redis-cli --scan --pattern '*product*' | xargs -r redis-cli del" >/dev/null
