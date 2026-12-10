#!/usr/bin/env bash
cd "$(dirname "$0")/../../../.."
kubectl apply -f infra/k8s/kirana/backend-config.yaml >/dev/null
kubectl -n kirana annotate deploy backend-web backend-worker --overwrite \
  kubernetes.io/change-cause="config: restore DB_HOST=postgres (incident restore)" >/dev/null
kubectl -n kirana rollout restart deploy/backend-web deploy/backend-worker >/dev/null
kubectl -n kirana rollout status deploy/backend-worker --timeout=300s >/dev/null
kubectl -n kirana rollout status deploy/backend-web --timeout=300s >/dev/null
