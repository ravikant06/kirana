#!/usr/bin/env bash
# A supplier catalog import (a Job writing straight to the database) adds one product whose pack
# size has a decimal: "Desi Cow Ghee (1.5 kg)". The code is unchanged.
kind load docker-image postgres:17 --name kirana >/dev/null 2>&1
kubectl -n external delete job supplier-import --ignore-not-found >/dev/null
kubectl apply -f - >/dev/null <<'YAML'
apiVersion: batch/v1
kind: Job
metadata:
  name: supplier-import
  namespace: external
  labels: { app: supplier-import }
spec:
  backoffLimit: 0
  ttlSecondsAfterFinished: 86400
  template:
    metadata:
      labels: { app: supplier-import }
    spec:
      restartPolicy: Never
      containers:
        - name: import
          image: postgres:17
          imagePullPolicy: IfNotPresent
          env:
            - { name: PGHOST, value: postgres.kirana }
            - { name: PGUSER, value: kirana }
            - { name: PGPASSWORD, value: kirana }
            - { name: PGDATABASE, value: kirana }
            - { name: PGAPPNAME, value: supplier-import }
          command: ["sh", "-c"]
          args:
            - |
              echo "supplier-import: importing feed amul-2026-12 (1 new product)"
              psql -v ON_ERROR_STOP=1 -c "
                INSERT INTO products (id, name, description, category, price, created_at, updated_at, version)
                VALUES (900001, 'Desi Cow Ghee (1.5 kg)', 'Pure desi cow ghee, granular, from Amul.', 'Oils & Ghee', 1150, now(), now(), 0)
                ON CONFLICT (id) DO UPDATE SET deleted_at = NULL, created_at = now(), updated_at = now();
                INSERT INTO inventory (product_id, quantity, updated_at) VALUES (900001, 40, now())
                ON CONFLICT (product_id) DO UPDATE SET quantity = 40, updated_at = now();"
              echo "supplier-import: done, 1 product imported (id 900001)"
YAML
kubectl -n external wait --for=condition=complete job/supplier-import --timeout=120s >/dev/null
# The product list is cached in Redis (Stage 4): drop that cache so the new product shows now.
docker exec kirana-redis-1 sh -c "redis-cli --scan --pattern '*product*' | xargs -r redis-cli del" >/dev/null
