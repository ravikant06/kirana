#!/usr/bin/env bash
# K8 checks: spans from Envoy, backend-web, backend-worker and kirana-ai reach Tempo; one order is one
# trace across the outbox and Kafka; SQL and outgoing HTTP are spans; idle work makes no traces; and
# logs, metrics and traces link to each other in Grafana. Queries go through Grafana's data sources
# (http://localhost/grafana), the same path a person or the RCA agent uses.
#
#   bash infra/k8s/tests/k8.sh
#
# Needs the cluster from up.sh with traffic running. Takes ~30 s. The slow-payment drill is in
# docs/stage-14.md K8, with its numbers.
set -u
cd "$(dirname "$0")/../../.."
GR="http://admin:kirana-grafana@localhost/grafana/api/datasources"
TEMPO="$GR/proxy/uid/tempo/api"
LOKI="$GR/proxy/uid/loki/loki/api/v1"
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
# traceql '<TraceQL>' [seconds back] → number of matching traces
traceql() {
  curl -s -G "$TEMPO/search" --data-urlencode "q=$1" --data-urlencode limit=50 \
    --data-urlencode "start=$(( $(date +%s) - ${2:-600} ))" --data-urlencode "end=$(date +%s)" \
    | python3 -c 'import sys,json; print(len(json.load(sys.stdin).get("traces",[])))'
}
# spans <trace id> → "service|deployment|span name" per span
spans() {
  curl -s "$TEMPO/v2/traces/$1" | python3 -c '
import sys, json
for rs in json.load(sys.stdin).get("trace", {}).get("resourceSpans", []):
    a = {x["key"]: list(x["value"].values())[0] for x in rs["resource"]["attributes"]}
    for ss in rs["scopeSpans"]:
        for s in ss["spans"]:
            print(a.get("service.name"), a.get("k8s.deployment.name", "-"), s["name"], sep="|")'
}

check "Grafana: Tempo data source healthy" "curl -s $GR/uid/tempo/health | grep -q '\"status\":\"OK\"'"

# 1. A request through the front door, with a trace id we choose: Envoy's span, the backend's
#    request span under it, and the SQL it ran.
TID=$(openssl rand -hex 16)
# A random far page: not in the Redis cache (Stage 5), so the database is really asked.
curl -s -o /dev/null -H "traceparent: 00-$TID-$(openssl rand -hex 8)-01" "http://localhost/api/products?size=3&page=$((RANDOM % 5000 + 1000))"
# Each sender flushes on its own schedule (Envoy and the backend every ~5 s): wait for both.
for _ in $(seq 1 30); do S=$(spans "$TID"); echo "$S" | grep -q "^kirana-backend" && echo "$S" | grep -q "^envoy-gateway" && break; sleep 1; done
S=$(spans "$TID")
echo "      trace $TID: $(echo "$S" | grep -c .) spans"
check "Envoy starts the trace (span from envoy-gateway)"     "echo \"\$S\" | grep -q '^envoy-gateway|'"
check "backend request span in the same trace"               "echo \"\$S\" | grep -q '|http get /products$'"
check "SQL statements are spans (query, connection)"         "echo \"\$S\" | grep -q '|query$' && echo \"\$S\" | grep -q '|connection$'"
check "spans carry the pod's deployment (k8sattributes)"     "echo \"\$S\" | grep -q '|backend-web|'"

# 2. One order, one trace: placed on backend-web, sent by the relay on backend-worker, consumed,
#    and the warehouse called (an outgoing HTTP span).
check "order trace crosses web → outbox → Kafka → worker" \
  "[ \$(traceql '{ resource.k8s.deployment.name = \"backend-web\" } && { name = \"orders.v1 process\" }') -ge 1 ]"
check "warehouse / payment calls are spans (HTTP POST)" \
  "[ \$(traceql '{ resource.k8s.deployment.name = \"backend-worker\" && name =~ \"HTTP POST.*\" }') -ge 1 ]"

# 3. kirana-ai exports too (chat, catalog consumer). Tag values cover the recent blocks.
check "kirana-ai spans in Tempo" \
  "curl -s $TEMPO/v2/search/tag/resource.service.name/values | grep -q '\"kirana-ai\"'"

# 4. Idle work makes no traces: the relay polls every 500 ms; none of its polls is a trace.
check "no traces for the outbox relay's idle poll" "[ \$(traceql '{ name =~ \"task outboxRelay.*\" }' 300) -eq 0 ]"

# 5. Links. Log → trace: a backend log line's trace_id opens a trace in Tempo.
LTID=$(curl -s -G "$LOKI/query_range" --data-urlencode 'query={namespace="kirana", component="web"} |= "Outbox: OrderPaid"' \
  --data-urlencode "start=$(( $(date +%s) - 600 ))000000000" --data-urlencode limit=1 \
  | python3 -c 'import sys,json; r=json.load(sys.stdin)["data"]["result"]; print(json.loads(r[0]["values"][0][1])["trace.id"] if r else "")')
echo "      log line's trace $LTID"
check "log line → its trace in Tempo" "[ -n \"$LTID\" ] && spans $LTID | grep -q 'orders.v1 send'"
# Metric → trace: latency buckets carry exemplars (a real request's trace id).
check "latency histogram has exemplars (metric → trace)" \
  "infra/k8s/promq 'http_server_requests_seconds_bucket' >/dev/null && kubectl get --raw \"/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query_exemplars?query=http_server_requests_seconds_bucket&start=\$(( \$(date +%s) - 300 ))&end=\$(date +%s)\" | grep -q trace_id"

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
