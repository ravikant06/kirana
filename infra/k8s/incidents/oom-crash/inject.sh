#!/usr/bin/env bash
# A "cost cut" change: backend-web's memory 768Mi → 450Mi, and the heap raised to 75% to
# "compensate". Heap + the JVM's non-heap no longer fit: under load the kernel kills the container.
source "$(dirname "$0")/../lib.sh"
save_revision backend-web kirana
kubectl -n kirana patch deploy backend-web --type=strategic -p '{
  "metadata": {"annotations": {"kubernetes.io/change-cause": "cost: right-size backend-web memory 768Mi -> 450Mi, heap 75%"}},
  "spec": {"template": {"spec": {"containers": [{"name": "backend",
    "resources": {"requests": {"memory": "450Mi"}, "limits": {"memory": "450Mi"}},
    "env": [{"name": "JAVA_OPTS", "value": "-XX:MaxRAMPercentage=75"}]}]}}}}' >/dev/null
kubectl -n kirana rollout status deploy/backend-web --timeout=300s >/dev/null || true
