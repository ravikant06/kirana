#!/usr/bin/env bash
# K9-lite checks (D93): the alert rules are loaded and evaluate cleanly, every alert links to a
# runbook that exists and to a service in the catalog, the catalog matches the cluster, and nothing
# fires on a healthy shop.
#
#   bash infra/k8s/tests/k9.sh
#
# Needs the cluster from up.sh with traffic running. Takes ~10 s. "No false alarms" looks back 30
# minutes, so run it at least 30 min after a drill. The drills (each alert fires on its fault) are in
# docs/stage-14.md K9, with their timings. Needs python3 with PyYAML.
set -u
cd "$(dirname "$0")/../../.."
P="/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1"
pass=0; fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }

T=$(mktemp -d); trap 'rm -r "$T"' EXIT
kubectl get --raw "$P/rules" > "$T/rules.json"
kubectl get deploy -A -o json > "$T/deploys.json"

# rules.py <what> : one checker over the rules, the catalog and the cluster; prints problems, exit 1 if any.
rules() {
python3 - "$1" "$T" <<'EOF'
import json, os, sys, yaml
what, tmp = sys.argv[1], sys.argv[2]
rules = [r for g in json.load(open(f"{tmp}/rules.json"))["data"]["groups"] for r in g["rules"] if r["type"] == "alerting"]
catalog = yaml.safe_load(open("docs/service-catalog.yaml"))["services"]
problems = []
if what == "loaded":
    problems = [] if len(rules) >= 12 else [f"only {len(rules)} alert rules"]
elif what == "healthy":
    problems = [f'{r["name"]}: {r["health"]} {r.get("lastError", "")}' for r in rules if r["health"] != "ok"]
elif what == "runbooks":
    for r in rules:
        rb = r["annotations"].get("runbook")
        if not rb or not os.path.exists(rb):
            problems.append(f'{r["name"]}: runbook {rb!r} missing')
        elif r["name"] not in open("docs/runbooks/README.md").read():
            problems.append(f'{r["name"]}: not in docs/runbooks/README.md')
elif what == "services":
    for r in rules:
        s = r["labels"].get("service")
        if s not in catalog:
            problems.append(f'{r["name"]}: service {s!r} not in the catalog')
        elif r["name"] not in (catalog[s].get("alerts") or []):
            problems.append(f'{r["name"]}: not listed under {s}.alerts in the catalog')
        if r["labels"].get("severity") not in ("page", "ticket"):
            problems.append(f'{r["name"]}: severity {r["labels"].get("severity")!r}')
elif what == "catalog":
    cluster = {f'{d["metadata"]["namespace"]}/{d["metadata"]["name"]}'
               for d in json.load(open(f"{tmp}/deploys.json"))["items"]
               if d["metadata"]["namespace"] in ("kirana", "external")
               or d["metadata"]["name"].startswith("envoy-kirana-")}
    listed = {s["deployment"] for s in catalog.values() if s.get("kind") == "deployment"}
    problems += [f"in the cluster, not in the catalog: {d}" for d in sorted(cluster - listed)]
    problems += [f"in the catalog, not in the cluster: {d}" for d in sorted(listed - cluster)]
    for name, s in catalog.items():
        for dep in (s.get("depends_on") or {}):
            if dep not in catalog:
                problems.append(f"{name} depends on {dep!r}, which isn't in the catalog")
for p in problems:
    print("      " + p, file=sys.stderr)
sys.exit(1 if problems else 0)
EOF
}

check "12 alert rules loaded in Prometheus"                  "rules loaded"
check "every rule evaluates without error"                   "rules healthy"
check "every alert's runbook exists (and is in the index)"   "rules runbooks"
check "every alert's service is in the catalog (with severity)" "rules services"
check "catalog = cluster (every Deployment listed, none stale; dependencies resolve)" "rules catalog"
check "nothing firing now on a healthy shop" \
  "[ \"\$(infra/k8s/promq 'count(ALERTS{alertstate=\"firing\"}) or vector(0)' | awk '{print \$NF}')\" = 0 ]"
check "no false alarms in the last 30 min" \
  "[ \"\$(infra/k8s/promq 'count(max_over_time(ALERTS{alertstate=\"firing\"}[30m])) or vector(0)' | awk '{print \$NF}')\" = 0 ]"

# Show the problems behind any failure.
for w in loaded healthy runbooks services catalog; do rules $w >/dev/null || true; done

echo; echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
