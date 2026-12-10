#!/usr/bin/env bash
# A "cleanup of unused secrets" deletes backend-jwt; the backend is restarted. The Secret is
# optional (D82), so each pod starts with its own generated key: a token from one pod fails on another.
kubectl -n kirana delete secret backend-jwt >/dev/null
kubectl -n kirana annotate deploy backend-web backend-worker --overwrite \
  kubernetes.io/change-cause="restart after secrets cleanup" >/dev/null
kubectl -n kirana rollout restart deploy/backend-web deploy/backend-worker >/dev/null
kubectl -n kirana rollout status deploy/backend-web --timeout=300s >/dev/null
