"""
Builds kirana-overview.json, the "Kirana overview" Grafana dashboard (K7). The dashboard is code:
edit the panel list below, run this, commit both files.

    python3 infra/k8s/observability/dashboards/build_overview.py

up.sh ships the JSON as a ConfigMap; Grafana's sidecar loads it. Every query here is one the RCA
agent can reuse: the panel title says what the number means, the PromQL how it's computed.
"""
import json
import pathlib

RATE = "$__rate_interval"
APP = 'application="kirana-backend", uri!~"/actuator.*"'


def ts(title, exprs, unit="short", w=12, h=8, desc="", stack=False, exemplars=False):
    """A time series panel; exprs = [(PromQL, legend)]. exemplars: dots linking to traces (K8)."""
    return {"type": "timeseries", "title": title, "description": desc, "w": w, "h": h,
            "targets": [{"expr": e, "legendFormat": l, "refId": chr(65 + i), "exemplar": exemplars}
                        for i, (e, l) in enumerate(exprs)],
            "fieldConfig": {"defaults": {"unit": unit, "custom": {"stacking": {"mode": "normal" if stack else "none"},
                                                                    "fillOpacity": 10}},
                            "overrides": []}}


def stat(title, expr, unit="short", w=6, h=4, desc="", thresholds=None):
    steps = [{"color": c, "value": v} for v, c in (thresholds or [(None, "green")])]
    return {"type": "stat", "title": title, "description": desc, "w": w, "h": h,
            "targets": [{"expr": expr, "refId": "A", "instant": True}],
            "fieldConfig": {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps}},
                            "overrides": []},
            "options": {"colorMode": "background", "reduceOptions": {"calcs": ["lastNotNull"]}}}


def row(title):
    return {"type": "row", "title": title, "w": 24, "h": 1, "collapsed": False, "panels": []}


PANELS = [
    row("Is the shop OK? (RED: rate, errors, duration)"),
    stat("Requests / s", f'sum(rate(http_server_requests_seconds_count{{{APP}}}[{RATE}]))', "reqps"),
    stat("Server errors (5xx)", f'sum(rate(http_server_requests_seconds_count{{{APP}, status=~"5.."}}[{RATE}])) '
         f'/ sum(rate(http_server_requests_seconds_count{{{APP}}}[{RATE}]))', "percentunit",
         thresholds=[(None, "green"), (0.01, "orange"), (0.05, "red")], desc="Share of requests answered 5xx."),
    stat("p95 latency, all endpoints", f'histogram_quantile(0.95, sum by (le) '
         f'(rate(http_server_requests_seconds_bucket{{{APP}}}[{RATE}])))', "s",
         thresholds=[(None, "green"), (0.5, "orange"), (1, "red")]),
    stat("Paid orders / min", f'sum(rate(http_server_requests_seconds_count{{{APP}, uri="/orders/{{id}}/payment/verify", '
         f'status="200"}}[{RATE}])) * 60', "short", desc="Successful payment verifications per minute."),
    ts("Requests / s by endpoint", [(f'sum by (method, uri) (rate(http_server_requests_seconds_count{{{APP}}}[{RATE}]))',
                                     "{{method}} {{uri}}")], "reqps"),
    ts("Errors / s by endpoint and status", [(f'sum by (uri, status) (rate(http_server_requests_seconds_count{{{APP}, '
                                              f'status=~"[45].."}}[{RATE}]))', "{{status}} {{uri}}")], "reqps",
       desc="4xx are usually the caller's problem (validation, auth, 409 conflicts); 5xx are ours."),
    ts("p95 latency by endpoint", [(f'histogram_quantile(0.95, sum by (le, uri) '
                                    f'(rate(http_server_requests_seconds_bucket{{{APP}}}[{RATE}])))', "{{uri}}")], "s",
       desc="Computed from the histogram buckets of all pods together (a per-pod p95 can't be averaged). "
            "Dots are exemplars: one real request each; click one to open its trace in Tempo.", exemplars=True),
    ts("Front door (Envoy) responses by class", [('sum by (envoy_cluster_name, envoy_response_code_class) '
                                                   f'(rate(envoy_cluster_upstream_rq_xx{{envoy_cluster_name=~"httproute/kirana/.*"}}[{RATE}]))',
                                                   "{{envoy_cluster_name}} {{envoy_response_code_class}}xx")], "reqps",
       desc="What the Gateway saw per route, including requests that never reached a pod (503 from Envoy)."),

    row("Async work: outbox and Kafka"),
    ts("Outbox: events waiting to be sent", [("max(kirana_outbox_waiting)", "waiting")], w=8,
       desc="Rises when the relay (backend-worker) is down or Kafka is unreachable; drains when it is back."),
    ts("Outbox: age of the oldest waiting event", [("max(kirana_outbox_oldest_waiting_seconds)", "oldest")], "s", w=8),
    ts("Dead letters (new, per hour)", [('sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~".*-dlt"}[1h]))',
                                         "{{topic}}")], w=8,
       desc="Records that failed every retry and were parked. Any is worth a look."),
    ts("Kafka consumer lag by group", [("sum by (consumergroup, topic) (kafka_consumergroup_lag)",
                                         "{{consumergroup}} ← {{topic}}")], w=24,
       desc="Records written but not yet handled. Growing = the consumer is down, stuck, or slower than "
            "producers. Read from the brokers (kafka-exporter), so it keeps reporting when the consumer is gone."),

    row("Dependencies: breakers, database, cache"),
    ts("Circuit breakers: pods not closed", [('sum by (name) (resilience4j_circuitbreaker_state{state=~"open|half_open|forced_open"})',
                                               "{{name}}")], w=8,
       desc="How many backend pods have this breaker OPEN (calls fail fast) or HALF_OPEN (testing). "
            "Each pod keeps its own breakers, so one pod can be open while another is still closed."),
    ts("DB connections in use / waiting (by pod)", [("max by (pod) (hikaricp_connections_active)", "active {{pod}}"),
                                                    ("max by (pod) (hikaricp_connections_pending)", "waiting {{pod}}")],
       w=8, desc="Waiting > 0 means requests queue for a connection: the pool is the bottleneck."),
    ts("Cache hit ratio", [('sum(rate(kirana_cache_requests_total{result="hit"}[5m])) / sum(rate(kirana_cache_requests_total[5m]))',
                            "hit ratio"),
                           ('sum(rate(kirana_cache_requests_total{result="bypass"}[5m])) / sum(rate(kirana_cache_requests_total[5m]))',
                            "bypass (Redis down)")], "percentunit", w=8),

    row("Pods: memory, CPU, restarts"),
    ts("Memory working set vs limit (kirana pods)",
       [('sum by (pod) (container_memory_working_set_bytes{namespace="kirana", container!=""})', "{{pod}}"),
        ('max by (pod) (kube_pod_container_resource_limits{namespace="kirana", resource="memory"})', "limit {{pod}}")],
       "bytes", desc="Working set = what the OOM killer counts. A pod near its limit line is about to be OOMKilled."),
    ts("JVM heap used (backend)", [('sum by (pod) (jvm_memory_used_bytes{application="kirana-backend", area="heap"})',
                                    "{{pod}}")], "bytes"),
    ts("CPU used (cores, kirana pods)", [('sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="kirana", container!=""}[' + RATE + ']))',
                                          "{{pod}}")], "short"),
    ts("Container restarts (last 1 h) and last exit reason",
       [('sum by (pod) (increase(kube_pod_container_status_restarts_total{namespace=~"kirana|external"}[1h]))', "restarts {{pod}}"),
        ('max by (pod, reason) (kube_pod_container_status_last_terminated_reason{namespace=~"kirana|external"})', "{{reason}} {{pod}}")],
       desc="Restarts, and why the last container ended: OOMKilled, Error, Completed. Kept after the pod is gone."),
    ts("Deployments: ready vs wanted", [('sum by (deployment) (kube_deployment_status_replicas_available{namespace=~"kirana|external"})',
                                         "ready {{deployment}}"),
                                        ('sum by (deployment) (kube_deployment_spec_replicas{namespace=~"kirana|external"})',
                                         "wanted {{deployment}}")], w=24),
]


def layout(panels):
    """Grafana needs x/y positions: fill rows left to right, 24 columns wide."""
    out, x, y, row_h = [], 0, 0, 0
    for i, p in enumerate(panels):
        w, h = p.pop("w"), p.pop("h")
        if x + w > 24 or p["type"] == "row":
            x, y, row_h = 0, y + row_h, 0
        p["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
        p["id"] = i + 1
        if p["type"] != "row":
            p["datasource"] = {"type": "prometheus", "uid": "prometheus"}
            for t in p["targets"]:
                t["datasource"] = p["datasource"]
        x, row_h = x + w, max(row_h, h)
        if p["type"] == "row":
            x, y, row_h = 0, y + h, 0
        out.append(p)
    return out


dashboard = {
    "uid": "kirana-overview",
    "title": "Kirana overview",
    "description": "K7: is the shop OK, where is it not, and why. Built by build_overview.py.",
    "tags": ["kirana", "k7"],
    "timezone": "browser",
    "refresh": "30s",
    "time": {"from": "now-1h", "to": "now"},
    "schemaVersion": 41,
    "editable": True,
    "panels": layout(PANELS),
}
out = pathlib.Path(__file__).with_name("kirana-overview.json")
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"wrote {out} ({len(dashboard['panels'])} panels)")
