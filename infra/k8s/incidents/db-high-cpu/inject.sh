#!/usr/bin/env bash
# A "nightly sales report" Job starts during the day and runs heavy queries on the shop's database,
# 4 at a time. The database has 2 CPUs (compose: cpus 2, like a small managed instance).
kind load docker-image postgres:17 --name kirana >/dev/null 2>&1
kubectl apply -f - >/dev/null <<'YAML'
apiVersion: batch/v1
kind: Job
metadata:
  name: sales-report
  namespace: external
  labels: { app: sales-report }
spec:
  backoffLimit: 0
  template:
    metadata:
      labels: { app: sales-report }
    spec:
      restartPolicy: Never
      containers:
        - name: report
          image: postgres:17
          imagePullPolicy: IfNotPresent
          env:
            - { name: PGHOST, value: postgres.kirana }
            - { name: PGUSER, value: kirana }
            - { name: PGPASSWORD, value: kirana }
            - { name: PGDATABASE, value: kirana }
            - { name: PGAPPNAME, value: sales-report }
          command: ["sh", "-c"]
          args:
            - |
              echo "sales-report: building the yearly sales report (4 workers)"
              for w in 1 2 3 4; do
                ( while true; do
                    psql -Atc "SELECT /* sales-report */ count(*) FROM (SELECT md5(g::text || o.id) FROM orders o CROSS JOIN generate_series(1, 4000) g) x" >/dev/null
                  done ) &
              done
              wait
YAML
