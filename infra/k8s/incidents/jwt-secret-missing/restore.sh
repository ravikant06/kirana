#!/usr/bin/env bash
cd "$(dirname "$0")/../../../.."
kubectl create secret generic backend-jwt -n kirana --dry-run=client -o yaml \
  --from-file=KIRANA_JWT_PRIVATE_KEY=backend/jwt-private.pem | kubectl apply -f - >/dev/null
kubectl -n kirana annotate deploy backend-web backend-worker --overwrite \
  kubernetes.io/change-cause="restart: restore backend-jwt" >/dev/null
kubectl -n kirana rollout restart deploy/backend-web deploy/backend-worker >/dev/null
kubectl -n kirana rollout status deploy/backend-web --timeout=300s >/dev/null
