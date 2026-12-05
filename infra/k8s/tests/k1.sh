#!/usr/bin/env bash
# K1 checks: probes and resources on every Kirana pod, and zero failed requests while web scales up.
#
#   bash infra/k8s/tests/k1.sh
#
# Needs the cluster from infra/k8s (backend + mocks applied). Takes ~1.5 minutes. Leaves web at 1.
set -u
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }

for d in kirana/backend-web kirana/backend-worker external/payment-mock external/warehouse-mock; do
  ns=${d%/*}; name=${d#*/}
  spec="kubectl get deploy $name -n $ns -o jsonpath"
  check "$name has a memory limit"      "[ -n \"\$($spec='{.spec.template.spec.containers[0].resources.limits.memory}')\" ]"
  check "$name has a readiness probe"   "[ -n \"\$($spec='{.spec.template.spec.containers[0].readinessProbe}')\" ]"
  check "$name has a liveness probe"    "[ -n \"\$($spec='{.spec.template.spec.containers[0].livenessProbe}')\" ]"
  check "$name is fully ready"          "[ \"\$($spec='{.status.readyReplicas}')\" = \"\$($spec='{.spec.replicas}')\" ]"
done
for d in backend-web backend-worker; do
  check "$d has a startup probe" "[ -n \"\$(kubectl get deploy $d -n kirana -o jsonpath='{.spec.template.spec.containers[0].startupProbe}')\" ]"
done
check "backend readiness endpoint answers UP" \
  "kubectl exec -n kirana deploy/backend-web -- curl -fs localhost:8080/actuator/health/readiness | grep -q UP"

# Readiness under load: scale web 1 -> 3 while a pod calls the Service non-stop. Any request that
# reaches a pod before Spring is ready fails (connection refused), so this must be 0.
kubectl scale deploy backend-web -n kirana --replicas=1 >/dev/null
kubectl rollout status deploy/backend-web -n kirana --timeout=180s >/dev/null
kubectl delete pod k1-load -n kirana --ignore-not-found >/dev/null
kubectl run k1-load -n kirana --restart=Never --quiet --image=curlimages/curl:8.11.1 -- sh -c '
  end=$(( $(date +%s) + 45 )); ok=0; bad=0
  while [ $(date +%s) -lt $end ]; do
    c=$(curl -s -o /dev/null -m 2 -w "%{http_code}" backend-web:8080/products?size=1)
    if [ "$c" = 200 ]; then ok=$((ok+1)); else bad=$((bad+1)); fi
  done; echo "ok=$ok failed=$bad"' >/dev/null
sleep 8
kubectl scale deploy backend-web -n kirana --replicas=3 >/dev/null
kubectl wait pod/k1-load -n kirana --for=jsonpath='{.status.phase}'=Succeeded --timeout=120s >/dev/null
result=$(kubectl logs k1-load -n kirana); kubectl delete pod k1-load -n kirana --wait=false >/dev/null
echo "      scale-up under load: $result"
check "0 failed requests while web scales 1 -> 3" "echo '$result' | grep -q 'failed=0'"
kubectl scale deploy backend-web -n kirana --replicas=1 >/dev/null

echo "K1: $pass passed, $fail failed"
[ "$fail" = 0 ]
