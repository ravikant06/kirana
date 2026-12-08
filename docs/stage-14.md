# Stage 14: Observability (K4–K10)

Phase 1's second half (D83, D84): give Kirana what an RCA agent needs: steady traffic, evidence
(logs, metrics, traces), alerts and runbooks, and an incident lab. Tests: `docs/phase-1-tests.md`.

## K4. Steady shopping traffic

**Built:** `infra/traffic/traffic.py` + `Dockerfile` (image `kirana-traffic:dev`, stdlib only);
`infra/k8s/external/traffic.yaml` (ConfigMap + Deployment); in `up.sh`; `infra/k8s/tests/k4.sh`
(6 checks). Decision D88. Run by Claude.

### What it does

```
traffic pod (external) ── Poisson arrivals, rate from /config/traffic.json ──┐
   50% browse      list a page, open 1–3 products                            │
   15% cart        browse + add 1–2 items, leave                             ├─► backend-web.kirana:8080
   35% buy         browse + cart + order → pay: 90% ok / 5% declined /       │
                   5% walk away (expiry job closes it)                       ├─► payment-mock.external:8090
    0% chat        one AI question (paid Gemini call; off by default)        └─► ai-api.kirana:8000
restocker (every 60 s, admin): stock < 20 → set to 200
summary line every 60 s: requests, errors, p95, orders, paid, declined, ...
```

### Run it

```bash
kubectl logs -n external deploy/traffic -f | grep summary         # one line per minute
kubectl edit cm traffic-config -n external                        # rate/mix; picked up in < 1 min
kubectl scale deploy/traffic -n external --replicas=0             # stop it
bash infra/k8s/tests/k4.sh                                        # 6 checks, ~3 min
```

### Results

| Test | Result |
|---|---|
| Steady load, 10 min at 60 sessions/min | 54–68 sessions and 9–36 orders every minute; **0 errors**; p95 43–95 ms; 217 orders PAID, all with a shipment id; 16 CREATED (declined / walked away, left to the expiry job) |
| Controls | rate 30 → 60 picked up in 7 s; 60 → 45 in 42 s (kubelet refresh of a mounted ConfigMap), no restart |

The baseline the later milestones compare against: **~0 server errors, p95 under 100 ms, ~20 orders
and ~18 payments a minute at 60 sessions/min.**

### Interview questions

1. Your load test sends a fixed 10 requests per second from one client and shows great latency.
   Production falls over at the same average rate. What did the test miss?
2. Why should an anomaly-detection or RCA system be built on top of a steady synthetic baseline,
   and what can synthetic traffic never show you?
