#!/usr/bin/env bash
# Deploy a backend commit that CI built (K3). The manual "CD" half: CI never touches the cluster.
#
#   infra/k8s/deploy.sh <sha>       full or short SHA of a commit whose CI run pushed an image
#   infra/k8s/deploy.sh             the current HEAD
#
# Sets both backend Deployments (web + worker, one image, D79) to ghcr.io/.../kirana-backend:<sha>
# and records WHY in the kubernetes.io/change-cause annotation, which `kubectl rollout history`
# shows per revision. Undo:  kubectl rollout undo deploy/backend-web deploy/backend-worker -n kirana
set -euo pipefail
cd "$(dirname "$0")/../.."
SHA=$(git rev-parse "${1:-HEAD}")                # full SHA: the tag CI pushed
IMAGE=ghcr.io/ravikant06/kirana-backend:$SHA
CAUSE="deploy ${SHA:0:12}: $(git log -1 --format=%s "$SHA") ($(whoami), $(date -u +%FT%TZ))"

# Fail before touching the cluster if CI never pushed this image (tests failed, or not pushed yet).
docker manifest inspect "$IMAGE" >/dev/null 2>&1 || { echo "no image $IMAGE (CI not green yet?)"; exit 1; }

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
