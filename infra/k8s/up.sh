#!/usr/bin/env bash
# The whole Kirana cluster from nothing, in one command (K2). Idempotent: safe to run again.
#
#   infra/k8s/up.sh            create the kind cluster (if missing) and deploy everything
#   infra/k8s/up.sh --reset    delete the cluster first (needed after kind-config.yaml changes)
#
# Then: http://localhost (shop), http://localhost:8090 (payment-mock). No port-forwards.
# Needs: Docker, kind, kubectl, helm; the images built (docker compose --profile app build, or
# docker build per part); compose infra running (this script starts it).
set -euo pipefail
cd "$(dirname "$0")/../.."                 # repo root
K=infra/k8s
EG_VERSION=1.10.0                         # Envoy Gateway (Helm chart), pinned

step() { printf '\n==> %s\n' "$*"; }

if [[ "${1:-}" == "--reset" ]]; then
  step "deleting cluster kirana"
  kind delete cluster --name kirana
fi

step "compose infra (managed-service stand-ins, D78)"
docker compose -f infra/docker-compose.yml up -d postgres redis kafka kafka-ui minio qdrant

if ! kind get clusters 2>/dev/null | grep -qx kirana; then
  step "creating cluster (fixed ports 80 and 8090, D86)"
  kind create cluster --config $K/kind-config.yaml
fi
kubectl config use-context kind-kirana >/dev/null

step "loading images into the nodes"
docker build -q -t kirana-traffic:dev infra/traffic/ >/dev/null     # tiny, stdlib only (K4)
docker build -q -t kirana-rca:dev kirana-rca/ >/dev/null            # the RCA agent (kirana-rca R0)
for img in kirana-backend:dev kirana-frontend:dev kirana-ai:dev \
           kirana-payment-mock:latest kirana-warehouse-mock:latest kirana-traffic:dev kirana-rca:dev; do
  kind load docker-image "$img" --name kirana
done

step "namespaces, infra aliases, config"
kubectl apply -f $K/namespaces.yaml -f $K/kirana/infra-services.yaml -f $K/kirana/backend-config.yaml

step "secrets (recreated from files every run)"
kubectl create secret generic backend-secrets -n kirana --dry-run=client -o yaml \
  --from-env-file=backend/.env --from-env-file=$K/kirana/backend-dev-secrets.env | kubectl apply -f -
kubectl create secret generic backend-jwt -n kirana --dry-run=client -o yaml \
  --from-file=KIRANA_JWT_PRIVATE_KEY=$K/kirana/jwt-private.pem | kubectl apply -f -
kubectl create secret generic kirana-ai-secrets -n kirana --dry-run=client -o yaml \
  --from-env-file=$K/kirana/kirana-ai-dev-secrets.env --from-env-file=kirana-ai/.env | kubectl apply -f -

step "Envoy Gateway $EG_VERSION (Helm)"
helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm --version $EG_VERSION \
  -n envoy-gateway-system --create-namespace --wait

step "observability: logs (K6), metrics (K7), traces (K8), before the apps so startup logs and spans are kept"
O=$K/observability
helm repo add grafana https://grafana.github.io/helm-charts >/dev/null 2>&1 || true
helm repo add grafana-community https://grafana-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update grafana grafana-community prometheus-community >/dev/null
kubectl create secret generic grafana-admin -n observability --dry-run=client -o yaml \
  --from-literal=admin-user=admin --from-literal=admin-password=kirana-grafana | kubectl apply -f -   # dev only
helm upgrade --install loki grafana/loki --version 7.7.0 -n observability -f $O/loki-values.yaml --wait --timeout 6m
helm upgrade --install alloy-logs grafana/alloy --version 1.16.0 -n observability -f $O/alloy-logs-values.yaml --wait
helm upgrade --install alloy-events grafana/alloy --version 1.16.0 -n observability -f $O/alloy-events-values.yaml --wait
helm upgrade --install grafana grafana-community/grafana --version 14.7.1 -n observability \
  -f $O/grafana-values.yaml --wait --timeout 6m
kubectl apply -f $O/grafana-route.yaml
kubectl apply -f $O/otlp-route.yaml        # kirana-rca R0: spans from the Mac (http://localhost/otlp)
# K7: metrics. Prometheus (+ kube-state-metrics), Kafka lag from the brokers, the dashboard as code.
helm upgrade --install prometheus prometheus-community/prometheus --version 31.0.2 -n observability \
  -f $O/prometheus-values.yaml -f $O/alert-rules.yaml --wait --timeout 6m   # K9: alert rules
helm upgrade --install kafka-exporter prometheus-community/prometheus-kafka-exporter --version 4.2.0 \
  -n observability -f $O/kafka-exporter-values.yaml --wait
# K10: Postgres' own metrics (active queries, longest transaction, top statements by time).
helm upgrade --install postgres-exporter prometheus-community/prometheus-postgres-exporter --version 8.3.1 \
  -n observability -f $O/postgres-exporter-values.yaml --wait
# K8: traces. Tempo stores them; alloy-traces is the collector apps and Envoy send spans to.
helm upgrade --install tempo grafana-community/tempo --version 3.2.1 -n observability \
  -f $O/tempo-values.yaml --wait --timeout 6m
helm upgrade --install alloy-traces grafana/alloy --version 1.16.0 -n observability -f $O/alloy-traces-values.yaml --wait
for f in $O/dashboards/*.json; do
  kubectl create configmap "dashboard-$(basename "$f" .json)" -n observability --from-file="$f" \
    --dry-run=client -o yaml | kubectl label --local -f - grafana_dashboard=1 -o yaml | kubectl apply -f -
done

step "apps"
kubectl apply -f $K/external/payment-mock.yaml -f $K/external/warehouse-mock.yaml
kubectl apply -f $K/kirana/backend.yaml
kubectl delete job ai-setup -n kirana --ignore-not-found     # a Job can't be re-applied in place
kubectl apply -f $K/kirana/kirana-ai.yaml
kubectl apply -f $K/kirana/frontend.yaml                     # after ai-api: nginx resolves its name at start
kubectl apply -f $K/kirana/gateway.yaml

step "waiting for everything to be ready"
kubectl wait -n kirana --for=condition=complete job/ai-setup --timeout=5m
for d in backend-web backend-worker ai-api ai-worker ai-catalog frontend; do
  kubectl rollout status -n kirana deploy/$d --timeout=5m
done
kubectl rollout status -n external deploy/payment-mock --timeout=2m
kubectl wait -n kirana --for=condition=Programmed gateway/kirana --timeout=3m
kubectl wait -n envoy-gateway-system pod -l gateway.envoyproxy.io/owning-gateway-name=kirana \
  --for=condition=Ready --timeout=3m

step "backend: the CI image of the last backend commit, by SHA (K3), if CI has pushed one"
if docker manifest inspect "ghcr.io/ravikant06/kirana-backend:$(git log -1 --format=%H -- backend .github/workflows/backend.yml)" >/dev/null 2>&1; then
  infra/k8s/deploy.sh
else
  echo "no CI image yet: backend stays on the local kirana-backend:dev"
fi

step "steady shopping traffic (K4)"
kubectl apply -f $K/external/traffic.yaml

step "RCA agent (kirana-rca R0): role + schema, read-only identity, migrations, check"
R=kirana-rca/deploy/k8s
docker exec -i kirana-postgres-1 psql -q -U kirana -d kirana < infra/seed/rca-schema.sql
kubectl apply -f $R/namespace.yaml -f $R/rbac.yaml -f $R/config.yaml
kubectl create secret generic rca-secrets -n rca --dry-run=client -o yaml \
  --from-env-file=$R/rca-dev-secrets.env | kubectl apply -f -
kubectl -n rca delete job rca-migrate rca-check --ignore-not-found
kubectl apply -f $R/migrate-job.yaml
kubectl -n rca wait --for=condition=complete job/rca-migrate --timeout=3m
kubectl apply -f $R/check-job.yaml
kubectl -n rca wait --for=condition=complete job/rca-check --timeout=3m || kubectl -n rca logs job/rca-check

step "smoke test"
for p in / /api/products /ai/health; do
  printf '%-15s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' http://localhost$p)"
done
printf '%-15s %s\n' "/grafana" "$(curl -s -o /dev/null -w '%{http_code}' http://localhost/grafana/api/health)"
printf '%-15s %s\n' ":8090/health" "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8090/health)"
echo
echo "Grafana: http://localhost/grafana (admin / kirana-grafana)"
echo "Shop: http://localhost   (first time on a new Qdrant volume: seed the KB, see stage-10.md K2)"
