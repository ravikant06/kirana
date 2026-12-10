#!/usr/bin/env bash
# Proves the answer keys: for each incident, wait until the shop is quiet (no alert pending or
# firing), inject, re-run `lab.sh verify` every minute until every piece of evidence is visible
# (or symptoms_after + 6 min pass), record how long it took, restore.
#
#   infra/k8s/incidents/validate.sh [id ...]        (default: all, in a low-interference order)
#
# Takes 3-4 hours for all 15 (alert windows need minutes to fill and to clear). Log: runs/validate-*.log
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"
ORDER="warehouse-down worker-at-zero redis-slow db-high-cpu payment-outage latent-bug qdrant-down
       gemini-bad-key ai-broken-package jwt-secret-missing oom-crash bad-config-crashloop bad-deploy
       db-down poison-message"
IDS=${*:-$ORDER}
mkdir -p "$HERE/runs"; LOG="$HERE/runs/validate-$(date +%Y%m%dT%H%M%S).log"
log() { echo "[$(date +%T)] $*" | tee -a "$LOG"; }
quiet() { [ -z "$(promv 'count(ALERTS)')" ]; }
minutes() {   # "5m" → 5
  python3 -c "import sys,yaml; v=str(yaml.safe_load(open(sys.argv[1]))['inject']['symptoms_after']); print(int(v.rstrip('m')))" "$HERE/$1/ground-truth.yaml"
}

for id in $IDS; do
  log "=== $id: waiting for a quiet shop"
  wait_for 1200 quiet || log "    still alerts after 20 min: $(infra_alerts=$(cd "$ROOT" && infra/k8s/promq 'ALERTS' | sed -E 's/.*alertname=([A-Za-z]+).*/\1/' | sort -u | tr '\n' ' '); echo "$infra_alerts") (continuing)"
  t0=$(date +%s)
  "$HERE/lab.sh" inject "$id" >> "$LOG" 2>&1 || { log "    INJECT FAILED"; "$HERE/lab.sh" restore "$id" >> "$LOG" 2>&1; continue; }
  deadline=$(( t0 + ($(minutes "$id") + 6) * 60 ))
  sleep 60
  while :; do
    if out=$("$HERE/lab.sh" verify "$id" 2>&1); then
      log "    all evidence visible after $(( ($(date +%s) - t0) / 60 )) min"; echo "$out" >> "$LOG"; break
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      log "    INCOMPLETE after $(( ($(date +%s) - t0) / 60 )) min:"; echo "$out" | tee -a "$LOG"; break
    fi
    sleep 60
  done
  "$HERE/lab.sh" restore "$id" >> "$LOG" 2>&1 && log "    restored" || log "    RESTORE FAILED"
done
log "done"
