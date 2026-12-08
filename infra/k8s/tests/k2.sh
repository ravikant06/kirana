#!/usr/bin/env bash
# K2 checks: everything in the cluster behind the Gateway, reached from the Mac with no port-forwards.
#
#   bash infra/k8s/tests/k2.sh
#
# Needs the cluster from infra/k8s/up.sh. Takes ~1.5 minutes (one real Gemini call).
set -u
G=http://localhost              # the Gateway (kind-config.yaml: localhost:80 → NodePort 30080)
PAY=http://localhost:8090       # payment-mock's checkout, as the browser reaches it
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
code() { curl -s -o /dev/null -w '%{http_code}' "$1"; }

# Routing: one address, three backends.
check "/ → frontend (nginx)"         "[ \$(code $G/) = 200 ] && curl -sI $G/ | grep -qi 'server: nginx'"
check "/orders → frontend (SPA path)" "[ \$(code $G/orders) = 200 ]"
check "/api/products → backend"      "[ \$(code $G/api/products) = 200 ] && curl -s $G/api/products | grep -q totalElements"
check "/ai/health → kirana-ai"       "curl -s $G/ai/health | grep -q ok"
check "payment-mock on :8090"        "[ \$(code $PAY/health) = 200 ]"
check "no kubectl port-forward"      "! pgrep -f 'kubectl port-forward'"

# Full flow, as the browser does it: login → cart → order → payment session → the checkout page's
# own call on :8090 → verify → the worker hands the paid order to the warehouse (shipmentId).
check "full flow: order PAID with a shipment id" "python3 - <<'PY'
import json, time, uuid, urllib.request
G, PAY = 'http://localhost/api', 'http://localhost:8090'
def call(method, url, body=None, token=None):
    h = {'Content-Type': 'application/json', 'Idempotency-Key': str(uuid.uuid4())}
    if token: h['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(url, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or 'null')
tok = call('POST', G + '/auth/login', {'email': 'ravi@kirana.test', 'password': 'kirana123'})['accessToken']
prod = next(p for p in call('GET', G + '/products?size=50')['content'] if p.get('stock', 1) > 0)
call('POST', G + '/cart/items', {'productId': prod['id'], 'quantity': 1}, tok)
placed = call('POST', G + '/orders', {'paymentProvider': 'mock'}, tok)
order, session = placed['order'], placed['payment']
assert session['checkoutUrl'].startswith(PAY), session
paid = call('POST', f\"{PAY}/checkout/{session['gatewayOrderId']}/attempt\", {'outcome': 'success'})
call('POST', f\"{G}/orders/{order['id']}/payment/verify\", {'gatewayOrderId': paid['razorpay_order_id'],
     'paymentId': paid['razorpay_payment_id'], 'signature': paid['razorpay_signature']}, tok)
for _ in range(30):
    o = call('GET', f\"{G}/orders/{order['id']}\", token=tok)
    if o['status'] == 'PAID' and o.get('shipmentId'): print(o['id'], o['shipmentId']); break
    time.sleep(1)
else:
    raise SystemExit(f'order {order[\"id\"]}: {o[\"status\"]}, shipment {o.get(\"shipmentId\")}')
PY"

# AI chat streams through the Gateway: more than one token event, and the request outlives
# Envoy's default 15 s timeout when the model is slow (the route sets 300 s).
TOKEN=$(curl -s -H 'Content-Type: application/json' -d '{"email":"ravi@kirana.test","password":"kirana123"}' \
  $G/api/auth/login | python3 -c 'import sys,json; print(json.load(sys.stdin)["accessToken"])')
SSE=$(curl -sN -m 180 $G/ai/v1/chat -H "Authorization: Bearer $TOKEN" -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' -d '{"message":"Can I return a damaged item?"}')
check "AI chat streams (several token events, then done)" \
  "[ \$(echo \"\$SSE\" | grep -c '^event: token') -gt 1 ] && echo \"\$SSE\" | grep -q '^event: done'"

# Restart survives: restart backend-web while requests keep coming. The shop must keep working
# afterwards. A few errors at the moment the old pod stops are expected until K3 (graceful shutdown).
( end=$((SECONDS+60)); while [ $SECONDS -lt $end ]; do code $G/api/products; echo; sleep 0.2; done ) > /tmp/k2-load.txt &
LOAD=$!
sleep 2; kubectl rollout restart deploy/backend-web -n kirana >/dev/null
kubectl rollout status deploy/backend-web -n kirana --timeout=180s >/dev/null
sleep 5; kill $LOAD 2>/dev/null; wait $LOAD 2>/dev/null
total=$(grep -c . /tmp/k2-load.txt); bad=$(grep -vc '^200$' /tmp/k2-load.txt)
echo "      during the restart: $bad failed of $total requests"
check "shop works after a backend-web restart" "[ \$(code $G/api/products) = 200 ] && [ \$(code $G/) = 200 ]"

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
