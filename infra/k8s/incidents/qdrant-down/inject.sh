#!/usr/bin/env bash
# The vector database stops. Only the AI assistant depends on it.
docker stop kirana-qdrant-1 >/dev/null
# The assistant has no synthetic traffic (chat costs a Gemini call): ask it twice so the failure shows.
source "$(dirname "$0")/../lib.sh"
T=$(admin_token)
for q in "Do you have Assam tea?" "What is your return policy?"; do
  curl -s -m 120 -o /dev/null -X POST http://localhost/ai/v1/chat -H "Authorization: Bearer $T" \
    -H 'Content-Type: application/json' -d "{\"message\":\"$q\"}"
done
