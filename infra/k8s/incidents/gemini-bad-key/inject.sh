#!/usr/bin/env bash
# The Gemini key is "rotated" to a wrong value, and the AI pods restarted to pick it up.
kubectl -n kirana get secret kirana-ai-secrets -o json > "$RUN_DIR/kirana-ai-secrets.json"
kubectl -n kirana patch secret kirana-ai-secrets -p \
  "{\"data\":{\"GEMINI_API_KEY\":\"$(printf 'AIzaSyD-rotated-2026-12-key-WRONG000000' | base64)\"}}" >/dev/null
kubectl -n kirana annotate deploy ai-api ai-worker ai-catalog --overwrite \
  kubernetes.io/change-cause="restart: pick up rotated GEMINI_API_KEY" >/dev/null
kubectl -n kirana rollout restart deploy/ai-api deploy/ai-worker deploy/ai-catalog >/dev/null
kubectl -n kirana rollout status deploy/ai-api --timeout=180s >/dev/null
source "$(dirname "$0")/../lib.sh"
T=$(admin_token)
for q in "Do you have Assam tea?" "How long does delivery take?"; do
  curl -s -m 120 -o /dev/null -X POST http://localhost/ai/v1/chat -H "Authorization: Bearer $T" \
    -H 'Content-Type: application/json' -d "{\"message\":\"$q\"}"
done
