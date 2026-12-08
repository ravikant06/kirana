#!/usr/bin/env bash
# K4 checks: the traffic generator runs, shops steadily with ~0 errors, and follows its config.
#
#   bash infra/k8s/tests/k4.sh
#
# Takes ~3 minutes. Leaves the rate at the file's value (traffic.yaml).
set -u
cd "$(dirname "$0")/../../.."
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
set_rate() {
  kubectl get cm traffic-config -n external -o json | python3 -c "
import json,sys; cm=json.load(sys.stdin); c=json.loads(cm['data']['traffic.json']); c['sessions_per_minute']=$1
cm['data']['traffic.json']=json.dumps(c, indent=2); print(json.dumps(cm))" | kubectl apply -f - >/dev/null
}

check "traffic pod is running" "[ \"\$(kubectl get deploy traffic -n external -o jsonpath='{.status.readyReplicas}')\" = 1 ]"

# Controls: a new rate is picked up within a minute, without a restart.
T0=$(date +%s); set_rate 45
until kubectl logs -n external deploy/traffic --since=2m | grep -q '"sessions_per_minute":45' || [ $(( $(date +%s) - T0 )) -gt 90 ]; do sleep 2; done
took=$(( $(date +%s) - T0 )); echo "      new rate picked up after ${took}s"
check "rate change followed within 60 s" "[ $took -le 60 ]"

# Steady: two full minutes at that rate, then read the generator's per-minute summaries.
sleep 130
S=$(kubectl logs -n external deploy/traffic --since=125s | grep summary | tail -2)
echo "$S" | cut -c1-200 | sed 's/^/      /'
sum() { echo "$S" | grep -o "$1=[0-9]*" | cut -d= -f2 | paste -sd+ - | bc; }
check "orders placed every minute"  "[ \$(echo \"\$S\" | grep -c 'orders=[1-9]') -eq 2 ]"
check "payments succeed every minute" "[ \$(echo \"\$S\" | grep -c 'paid=[1-9]') -eq 2 ]"
check "no server errors (5xx, connection)" "[ \"\$(sum errors)\" = 0 ]"
check "no failed sessions" "! echo \"\$S\" | grep -q failed_sessions"

kubectl apply -f infra/k8s/external/traffic.yaml >/dev/null      # back to the file's rate
echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
