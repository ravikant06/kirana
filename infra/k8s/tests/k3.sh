#!/usr/bin/env bash
# K3 checks: CI image by SHA, deployed by SHA with a recorded cause, zero-downtime rollout, clean exits.
#
#   bash infra/k8s/tests/k3.sh
#
# Needs: the cluster (up.sh), the backend deployed with infra/k8s/deploy.sh, gh logged in.
# Takes ~3 minutes (one rollout of web under load). The drills (bad deploy + undo, Flyway with
# old and new pods) are run by hand; see docs/stage-10.md K3.
set -u
cd "$(dirname "$0")/../../.."
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
img() { kubectl get deploy/$1 -n kirana -o jsonpath='{.spec.template.spec.containers[0].image}'; }

WEB=$(img backend-web); SHA=${WEB##*:}
check "web runs a GHCR image tagged with a commit SHA"  "[[ \$WEB =~ ^ghcr.io/.*/kirana-backend:[0-9a-f]{40}$ ]]"
check "worker runs the same image as web"               "[ \"\$(img backend-worker)\" = \"\$WEB\" ]"
check "that SHA is a commit in this repo"               "git cat-file -e $SHA^{commit}"
check "CI for that commit is green"                     "gh run list --commit $SHA --workflow backend.yml --json conclusion -q '.[].conclusion' | grep -qx success"
check "image has amd64 and arm64 variants"              "docker manifest inspect \$WEB | grep -q '\"arm64\"' && docker manifest inspect \$WEB | grep -q '\"amd64\"'"
check "current revision records a change cause"         "kubectl rollout history deploy/backend-web -n kirana | tail -2 | grep -qE '(deploy|rollback) '"

# Zero-downtime rollout: restart web (2 replicas) under ~10 concurrent clients, and record how
# each old pod's container ended. Graceful shutdown + SIGTERM handler: 0 failures, exit 0.
kubectl scale deploy/backend-web -n kirana --replicas=2 >/dev/null
kubectl rollout status deploy/backend-web -n kirana --timeout=3m >/dev/null
OLD=$(kubectl get pods -n kirana -l component=web -o jsonpath='{.items[*].metadata.name}')
kubectl get pods -n kirana -l component=web -w -o jsonpath='{.metadata.name} {.status.containerStatuses[0].state.terminated.reason} {.status.containerStatuses[0].state.terminated.exitCode}{"\n"}' > /tmp/k3-watch.txt 2>/dev/null &
W=$!
python3 infra/k8s/tests/rollout_load.py --seconds 90 --workers 10 > /tmp/k3-load.txt &
L=$!
sleep 3; kubectl rollout restart deploy/backend-web -n kirana >/dev/null
kubectl rollout status deploy/backend-web -n kirana --timeout=4m >/dev/null
wait $L; sleep 3; kill $W 2>/dev/null
echo "      load during rollout: $(cat /tmp/k3-load.txt)"
check "0 failed requests during the rollout" "grep -q 'failed 0 ' /tmp/k3-load.txt"
for p in $OLD; do
  end=$(grep "^$p [A-Z]" /tmp/k3-watch.txt | tail -1)
  echo "      $end"
  check "old pod $p ended Completed (exit 0)" "[ \"\${end#* }\" = 'Completed 0' ]"
done

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
