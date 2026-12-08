#!/usr/bin/env bash
# K5 checks: every log line is ECS JSON, and one trace id follows work across pods, Kafka and services.
#
#   bash infra/k8s/tests/k5.sh
#
# Needs the cluster with the traffic generator running (orders being paid). Takes ~30 s.
# Tip: `kubectl logs -l <selector>` shows only the last 10 lines per pod unless --tail=-1.
set -u
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
logs() { kubectl logs -n kirana -l "$1" --tail=-1 --since="${2:-10m}" --prefix=true 2>/dev/null; }
T=/tmp/k5; mkdir -p $T

# 1. JSON: every line since each container started, with the ECS fields the agent will query.
for c in web worker api catalog ai-worker; do
  case $c in
    web|worker) sel="app=backend,component=$c" ;;
    ai-worker)  sel="app=kirana-ai,component=worker" ;;
    *)          sel="app=kirana-ai,component=$c" ;;
  esac
  kubectl logs -n kirana -l "$sel" --tail=-1 --prefix=true > $T/$c.log 2>/dev/null
  check "$c: every line is ECS JSON (log.level, service.name, service.node.name)" "python3 - $T/$c.log <<'PY'
import json, sys
lines = [l.partition(' ')[2] for l in open(sys.argv[1]) if l.strip()]
assert lines, 'no lines'
for l in lines:
    j = json.loads(l)
    assert j['log']['level'] and j['service']['name'] and j['service']['node']['name'], l[:200]
PY"
done
check "every backend request line has a trace.id" "python3 - $T/web.log <<'PY'
import json, sys
req = [json.loads(l.partition(' ')[2]) for l in open(sys.argv[1]) if 'QueryMetricsFilter' in l]
assert req and all(len(j.get('trace.id', '')) == 32 for j in req), len(req)
PY"

# 2. Across Kafka: the latest paid order's trace id in web (HTTP) → worker (relay) → worker (consumer).
TID=$(python3 - $T/web.log <<'PY'
import json, sys
hits = [json.loads(l.partition(' ')[2]) for l in open(sys.argv[1]) if 'Outbox: OrderPaid for order' in l]
print(hits[-1]['trace.id'] if hits else '')
PY
)
echo "      following trace $TID"
logs app=backend 10m | grep "\"trace.id\":\"$TID\"" > $T/trace.log
check "same trace: web writes OrderPaid (HTTP request)" "grep -q 'backend-web.*Outbox: OrderPaid' $T/trace.log"
check "same trace: worker relay publishes it"           "grep -q 'backend-worker.*Outbox relay: OrderPaid' $T/trace.log"
check "same trace: worker consumer sends it to the warehouse" "grep -q 'backend-worker.*sent to the warehouse' $T/trace.log"
check "order.id on all three"                           "[ \$(grep -c '\"order.id\"' $T/trace.log) -ge 3 ]"

# 3. Across services: a product change made with our own traceparent reaches kirana-ai's catalog consumer.
G=http://localhost/api
TOKEN=$(curl -s -H 'Content-Type: application/json' -d '{"email":"ravi@kirana.test","password":"kirana123"}' $G/auth/login \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["accessToken"])')
TID2=$(openssl rand -hex 16)
PID=$(curl -s -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -H "traceparent: 00-$TID2-$(openssl rand -hex 8)-01" \
  -d '{"name":"K5 check tea","description":"temporary","price":"10","category":"Beverages"}' $G/products \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
for _ in $(seq 1 20); do logs component=catalog 2m | grep -q "$TID2" && break; sleep 1; done
check "curl's traceparent → backend → relay → kirana-ai catalog consumer" \
  "logs component=catalog 2m | grep '$TID2' | grep -q 'indexed'"
curl -s -o /dev/null -X DELETE -H "Authorization: Bearer $TOKEN" $G/products/$PID

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
