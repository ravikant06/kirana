#!/usr/bin/env bash
# A config change points the backend at a "new primary" database host that doesn't exist, and
# restarts it. New pods can't start. backend-web keeps its old pods (rolling update); the worker
# is Recreate, so it is simply gone.
kubectl -n kirana patch configmap backend-config -p '{"data":{"DB_HOST":"postgres-primary.kirana"}}' >/dev/null
kubectl -n kirana annotate deploy backend-web backend-worker --overwrite \
  kubernetes.io/change-cause="config: move to the new primary DB endpoint (postgres-primary)" >/dev/null
kubectl -n kirana rollout restart deploy/backend-web deploy/backend-worker >/dev/null
