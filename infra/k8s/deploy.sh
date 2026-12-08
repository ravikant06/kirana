#!/usr/bin/env bash
# Deploy a backend commit that CI built (K3). The manual "CD" half: CI never touches the cluster.
#
#   infra/k8s/deploy.sh <sha>       full or short SHA of a commit whose CI run pushed an image
#   infra/k8s/deploy.sh             the current HEAD
#   infra/k8s/deploy.sh undo        roll both back one revision, recording it as a rollback
#
# Sets both backend Deployments (web + worker, one image, D79) to ghcr.io/.../kirana-backend:<sha>
# and records WHY in the kubernetes.io/change-cause annotation, which `kubectl rollout history`
# shows per revision.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [[ "${1:-}" == "undo" ]]; then
  # A plain `rollout undo` keeps the Deployment's current change-cause, so the rollback revision
  # would claim to be the bad deploy. Write the real cause first.
  from=$(kubectl get deploy/backend-web -n kirana -o jsonpath='{.spec.template.spec.containers[0].image}')
  CAUSE="rollback from ${from##*:} ($(whoami), $(date -u +%FT%TZ))"
  for d in backend-web backend-worker; do
    kubectl annotate deploy/$d -n kirana kubernetes.io/change-cause="${CAUSE:0:200}" --overwrite >/dev/null
    kubectl rollout undo deploy/$d -n kirana
  done
  for d in backend-web backend-worker; do kubectl rollout status deploy/$d -n kirana --timeout=5m; done
  kubectl rollout history deploy/backend-web -n kirana | tail -3
  exit 0
fi
SHA=$(git rev-parse "${1:-HEAD}")                # full SHA: the tag CI pushed
IMAGE=ghcr.io/ravikant06/kirana-backend:$SHA
CAUSE="deploy ${SHA:0:12}: $(git log -1 --format=%s "$SHA") ($(whoami), $(date -u +%FT%TZ))"

# Fail before touching the cluster if CI never pushed this image (tests failed, or not pushed yet).
docker manifest inspect "$IMAGE" >/dev/null 2>&1 || { echo "no image $IMAGE (CI not green yet?)"; exit 1; }
# ...or if it has no variant for the nodes' CPU (the first K3 deploy: ImagePullBackOff, "no match
# for platform in manifest").
ARCH=$(kubectl get nodes -o jsonpath='{.items[0].status.nodeInfo.architecture}')
docker manifest inspect "$IMAGE" | grep -q "\"architecture\": \"$ARCH\"" \
  || { echo "image $IMAGE has no linux/$ARCH variant"; exit 1; }

for d in backend-web backend-worker; do
  # Annotate first, then change the image: the new revision records this cause.
  kubectl annotate deploy/$d -n kirana kubernetes.io/change-cause="$CAUSE" --overwrite >/dev/null
  kubectl set image deploy/$d -n kirana backend="$IMAGE"
done
for d in backend-web backend-worker; do
  kubectl rollout status deploy/$d -n kirana --timeout=5m
done
echo "deployed $IMAGE"
kubectl rollout history deploy/backend-web -n kirana | tail -3
