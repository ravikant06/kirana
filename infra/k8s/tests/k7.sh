#!/usr/bin/env bash
# K7 checks: every scrape target up, the metrics the dashboard and alerts need exist and move, the
# dashboard is loaded, and actuator is no longer public.
#
#   bash infra/k8s/tests/k7.sh
#
# Needs the cluster from up.sh with traffic running. Takes ~20 s. The drills (worker down → outbox
# backlog, warehouse down → lag, payment-mock down → breaker OPEN, heap too big → memory climbs to
# the limit) are in docs/stage-14.md K7, with their numbers.
set -u
cd "$(dirname "$0")/../../.."
Q=infra/k8s/promq
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
val() { $Q "$1" | awk '{print $NF}' | head -1; }     # the first series' value
nseries() { $Q "$1" | grep -c . ; }

check "every scrape target is up"           "[ \"\$(val 'count(up == 0) or vector(0)')\" = 0 ]"
check "both backend web pods and the worker are scraped" "[ \$(nseries 'up{app=\"backend\"} == 1') -ge 3 ]"
check "RED: requests flowing (rate > 0)"   "python3 -c 'import sys; sys.exit(0 if float(\"$(val 'sum(rate(http_server_requests_seconds_count{application="kirana-backend"}[2m]))')\") > 0 else 1)'"
check "RED: p95 per endpoint computable"   "[ \$(nseries 'histogram_quantile(0.95, sum by (le, uri) (rate(http_server_requests_seconds_bucket{application=\"kirana-backend\"}[5m]))) > 0') -ge 3 ]"
check "outbox gauge reported by every backend pod" "[ \$(nseries 'kirana_outbox_waiting') -ge 3 ]"
check "Kafka lag for all 5 consumer groups" "[ \$(nseries 'sum by (consumergroup) (kafka_consumergroup_lag)') -ge 5 ]"
check "circuit breaker state per pod"      "[ \$(nseries 'resilience4j_circuitbreaker_state{name=\"payment-mock\", state=\"closed\"}') -ge 3 ]"
check "DB pool, cache, JVM metrics"        "[ \$(nseries 'hikaricp_connections_active') -ge 3 ] && [ \$(nseries 'kirana_cache_requests_total') -ge 1 ] && [ \$(nseries 'jvm_memory_used_bytes{area=\"heap\"}') -ge 3 ]"
check "kube-state-metrics: limits, restarts, replicas" "[ \$(nseries 'kube_pod_container_resource_limits{namespace=\"kirana\", resource=\"memory\"}') -ge 5 ]"
check "cAdvisor: container memory per pod" "[ \$(nseries 'container_memory_working_set_bytes{namespace=\"kirana\", container!=\"\"}') -ge 5 ]"
check "Grafana: dashboard 'Kirana overview' loaded" \
  "curl -s http://admin:kirana-grafana@localhost/grafana/api/dashboards/uid/kirana-overview | grep -q '\"title\":\"Kirana overview\"'"
check "Grafana: Prometheus data source healthy" \
  "curl -s http://admin:kirana-grafana@localhost/grafana/api/datasources/uid/prometheus/health | grep -q '\"status\":\"OK\"'"
check "actuator not public (/api/actuator/prometheus → 404)" \
  "[ \"\$(curl -s -o /dev/null -w '%{http_code}' http://localhost/api/actuator/prometheus)\" = 404 ]"

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
