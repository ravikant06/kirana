# Helpers for the incident lab (K10). Sourced by lab.sh, the inject/restore scripts, and the
# evidence checks in each ground-truth.yaml. Every helper prints nothing on success, and returns 0
# when the evidence is there, so a check reads as a sentence:
#     alert_firing CircuitBreakerOpen 'name="payment-mock"'
#     loki_has '{namespace="kirana", component="web"} |= "is unavailable"' 10
# Queries go through Grafana's data sources (like the RCA agent will) and the API server proxy.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
GRAFANA="http://admin:kirana-grafana@localhost/grafana/api/datasources/proxy/uid"
PROM="/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1"

# promv '<PromQL>' → the first series' value (empty if no series)
promv() {
  kubectl get --raw "$PROM/query?query=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$1")" \
    | python3 -c 'import sys,json; r=json.load(sys.stdin)["data"]["result"]; print(r[0]["value"][1] if r else "")'
}
# prom_label '<PromQL>' <label> → that label of the first series (e.g. the SQL text of the top statement)
prom_label() {
  kubectl get --raw "$PROM/query?query=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$1")" \
    | python3 -c 'import sys,json; r=json.load(sys.stdin)["data"]["result"]; print(r[0]["metric"].get(sys.argv[1], "") if r else "")' "$2"
}
# prom_gt '<PromQL>' <n> → true if the first series' value > n
prom_gt() { local v; v=$(promv "$1"); [ -n "$v" ] && python3 -c "import sys; sys.exit(0 if float('$v') > float('$2') else 1)"; }
# prom_any '<PromQL>' → true if the query returns at least one series
prom_any() { [ -n "$(promv "$1")" ]; }
# alert_firing <alertname> ['label="value", ...'] → true if that alert is firing (optionally with labels)
alert_firing() { prom_any "ALERTS{alertname=\"$1\", alertstate=\"firing\"${2:+, $2}}"; }
# alert_active <alertname> [labels] → pending or firing (for faults shorter than the alert's `for:`)
alert_active() { prom_any "ALERTS{alertname=\"$1\"${2:+, $2}}"; }

# loki_count '<LogQL>' [minutes=15] → number of matching lines
loki_count() {
  curl -s -G "$GRAFANA/loki/loki/api/v1/query_range" --data-urlencode "query=$1" \
    --data-urlencode "start=$(( $(date +%s) - ${2:-15} * 60 ))000000000" --data-urlencode limit=5000 \
    | python3 -c 'import sys,json; print(sum(len(s["values"]) for s in json.load(sys.stdin)["data"]["result"]))'
}
loki_has() { [ "$(loki_count "$1" "${2:-15}")" -gt 0 ]; }

# tempo_count '<TraceQL>' [minutes=15] → number of matching traces (up to 100)
tempo_count() {
  curl -s -G "$GRAFANA/tempo/api/search" --data-urlencode "q=$1" --data-urlencode limit=100 \
    --data-urlencode "start=$(( $(date +%s) - ${2:-15} * 60 ))" --data-urlencode "end=$(date +%s)" \
    | python3 -c 'import sys,json; print(len(json.load(sys.stdin).get("traces",[])))'
}
tempo_has() { [ "$(tempo_count "$1" "${2:-15}")" -gt 0 ]; }

# k8s_event <text> [minutes=30] → a Kubernetes event mentioning <text> was recorded (kept in Loki, K6)
k8s_event() { loki_has "{job=\"kubernetes-events\"} |= \"$1\"" "${2:-30}"; }

# change_cause <deployment> <namespace> <text> → the latest rollout's change-cause mentions <text>
change_cause() {
  kubectl get deploy "$1" -n "$2" -o jsonpath='{.metadata.annotations.kubernetes\.io/change-cause}' | grep -q -- "$3"
}

# admin_token → a bearer token for ravi@kirana.test (demo password, dev only)
admin_token() {
  curl -s -X POST http://localhost/api/auth/login -H 'Content-Type: application/json' \
    -d '{"email":"ravi@kirana.test","password":"kirana123"}' | python3 -c 'import sys,json; print(json.load(sys.stdin)["accessToken"])'
}

# wait_for <seconds> <command...> → retries the command every 10 s until it succeeds or time runs out
wait_for() {
  local until=$(( $(date +%s) + $1 )); shift
  until "$@" >/dev/null 2>&1; do [ "$(date +%s)" -ge "$until" ] && return 1; sleep 10; done
}

# save_revision <deployment> <namespace> → remembers the current revision in $RUN_DIR
save_revision() {
  kubectl -n "$2" get deploy "$1" -o jsonpath='{.metadata.annotations.deployment\.kubernetes\.io/revision}' > "$RUN_DIR/$1.revision"
}
# restore_revision <deployment> <namespace> → rolls back to the saved revision (exactly that pod template)
restore_revision() {
  kubectl -n "$2" rollout undo "deploy/$1" --to-revision="$(cat "$RUN_DIR/$1.revision")" >/dev/null
  kubectl -n "$2" annotate deploy "$1" --overwrite kubernetes.io/change-cause="rollback to revision $(cat "$RUN_DIR/$1.revision") (incident restore)" >/dev/null
  kubectl -n "$2" rollout status "deploy/$1" --timeout=300s >/dev/null
}

# rollout_age_min <deployment> <namespace> → minutes since its newest ReplicaSet was created
# ("when was this last deployed or restarted")
rollout_age_min() {
  kubectl -n "$2" get rs -l "$(kubectl -n "$2" get deploy "$1" -o jsonpath='{.spec.selector.matchLabels}' \
    | python3 -c 'import sys,json; print(",".join(f"{k}={v}" for k,v in json.load(sys.stdin).items()))')" \
    -o jsonpath='{range .items[*]}{.metadata.creationTimestamp}{"\n"}{end}' | sort | tail -1 \
    | python3 -c 'import sys,datetime; t=datetime.datetime.fromisoformat(sys.stdin.read().strip().replace("Z","+00:00")); print(int((datetime.datetime.now(datetime.timezone.utc)-t).total_seconds()//60))'
}
