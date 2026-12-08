#!/usr/bin/env bash
# K6 checks: every pod's logs reach Loki fast, a trace is searchable across pods, Kubernetes events are
# kept, and a restarted pod's earlier logs stay searchable. Queries go through Grafana's Loki data
# source (http://localhost/grafana), the same path a person or the RCA agent uses.
#
#   bash infra/k8s/tests/k6.sh
#
# Needs the cluster from up.sh with traffic running. Takes ~1 minute. The "events older than 1 hour"
# test needs a real hour of waiting: see docs/stage-14.md K6.
set -u
G="http://admin:kirana-grafana@localhost/grafana/api/datasources/proxy/uid/loki/loki/api/v1"
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
q() {   # q '<LogQL>' <seconds back> → number of lines
  curl -s -G "$G/query_range" --data-urlencode "query=$1" --data-urlencode "start=$(( $(date +%s) - $2 ))000000000" \
    --data-urlencode limit=5000 | python3 -c 'import sys,json; print(sum(len(s["values"]) for s in json.load(sys.stdin)["data"]["result"]))'
}

check "Grafana answers through the Gateway" "curl -sf http://localhost/grafana/api/health"
check "Grafana's Loki data source is healthy" \
  "curl -s http://admin:kirana-grafana@localhost/grafana/api/datasources/uid/loki/health | grep -q '\"status\":\"OK\"'"

# 1. Ingestion: a unique line written to every kirana pod's stdout is searchable within 10 s.
M="k6-marker-$(date +%s)"
PODS=$(kubectl get pods -n kirana --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}')
for p in $PODS; do kubectl exec -n kirana "$p" -- sh -c "echo $M-$p > /proc/1/fd/1"; done
T0=$(date +%s)
want=$(echo $PODS | wc -w | tr -d ' ')
until [ "$(q "{namespace=\"kirana\"} |= \"$M\"" 60)" -ge "$want" ] || [ $(( $(date +%s) - T0 )) -gt 30 ]; do sleep 1; done
took=$(( $(date +%s) - T0 ))
got=$(q "{namespace=\"kirana\"} |= \"$M\"" 60)
echo "      $got of $want pods' marker lines in Loki after ${took}s"
check "every kirana pod's logs reach Loki within 10 s" "[ $got -eq $want ] && [ $took -le 10 ]"

# 2. By trace: the latest paid order's trace id finds its whole story (web, relay, consumer).
TID=$(curl -s -G "$G/query_range" --data-urlencode 'query={namespace="kirana", component="web"} |= "Outbox: OrderPaid"' \
  --data-urlencode "start=$(( $(date +%s) - 600 ))000000000" --data-urlencode limit=1 \
  | python3 -c 'import sys,json; r=json.load(sys.stdin)["data"]["result"]; print(json.loads(r[0]["values"][0][1])["trace.id"] if r else "")')
echo "      trace $TID"
check "trace search: web + worker relay + worker consumer lines" \
  "[ \$(q '{namespace=\"kirana\", pod=~\"backend-web.*\"} |= \"$TID\"' 900) -ge 1 ] && \
   [ \$(q '{namespace=\"kirana\", pod=~\"backend-worker.*\"} |= \"$TID\" |= \"Outbox relay\"' 900) -ge 1 ] && \
   [ \$(q '{namespace=\"kirana\", pod=~\"backend-worker.*\"} |= \"$TID\" |= \"warehouse\"' 900) -ge 1 ]"
check "trace_id is structured metadata (filter without text search)" "[ \$(q '{namespace=\"kirana\"} | trace_id=\"$TID\"' 900) -ge 3 ]"

# 3. Pod restart: delete a frontend pod; its earlier lines stay searchable by its (gone) name.
OLD=$(kubectl get pods -n kirana -l app=frontend -o jsonpath='{.items[0].metadata.name}')
kubectl delete pod -n kirana "$OLD" --wait=true >/dev/null
sleep 3
check "deleted pod $OLD: its earlier lines still in Loki" "[ \$(q '{pod=\"$OLD\"}' 3600) -ge 1 ]"
check "the deletion is in Loki as Kubernetes events (Killing)" \
  "[ \$(q '{job=\"kubernetes-events\"} |= \"$OLD\" |= \"Killing\"' 120) -ge 1 ]"

# 4. Nothing dropped by Loki's ingestion limits (it happened once: 36,998 lines at first start).
check "Loki discarded no lines" \
  "! kubectl get --raw /api/v1/namespaces/observability/pods/loki-0:3100/proxy/metrics | grep -E '^loki_discarded_samples_total' | grep -vq ' 0$'"

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
