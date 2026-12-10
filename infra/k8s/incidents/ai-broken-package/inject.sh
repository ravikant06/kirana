#!/usr/bin/env bash
# kirana-ai is deployed from branch incident/ai-broken-package ("kirana-ai: drop unused
# dependencies"), which removed opentelemetry-instrumentation-httpx from pyproject.toml: the code
# still imports it. The image is tagged with the commit SHA.
cd "$(dirname "$0")/../../../.."
source infra/k8s/incidents/lib.sh
git fetch -q origin incident/ai-broken-package
SHA=$(git rev-parse --short=12 origin/incident/ai-broken-package)
if ! docker image inspect "kirana-ai:$SHA" >/dev/null 2>&1; then
  WT=$(mktemp -d); git worktree add -q "$WT" "$SHA"
  docker build -q -t "kirana-ai:$SHA" "$WT/kirana-ai" >/dev/null; git worktree remove --force "$WT"
fi
kind load docker-image "kirana-ai:$SHA" --name kirana >/dev/null 2>&1
for d in ai-api ai-worker ai-catalog; do save_revision $d kirana; done
kubectl -n kirana set image deploy/ai-api deploy/ai-worker deploy/ai-catalog "*=kirana-ai:$SHA" >/dev/null
kubectl -n kirana annotate deploy ai-api ai-worker ai-catalog --overwrite \
  kubernetes.io/change-cause="deploy kirana-ai $SHA: kirana-ai: drop unused dependencies" >/dev/null
