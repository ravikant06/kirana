#!/usr/bin/env bash
cd "$(dirname "$0")/../../../.."
kubectl create secret generic kirana-ai-secrets -n kirana --dry-run=client -o yaml \
  --from-env-file=infra/k8s/kirana/kirana-ai-dev-secrets.env --from-env-file=kirana-ai/.env | kubectl apply -f - >/dev/null
kubectl -n kirana annotate deploy ai-api ai-worker ai-catalog --overwrite \
  kubernetes.io/change-cause="restart: restore GEMINI_API_KEY" >/dev/null
kubectl -n kirana rollout restart deploy/ai-api deploy/ai-worker deploy/ai-catalog >/dev/null
kubectl -n kirana rollout status deploy/ai-api --timeout=180s >/dev/null
