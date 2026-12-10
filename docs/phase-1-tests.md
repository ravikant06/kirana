# Phase 1 test plan (K1–K10)

A milestone is done only when every line of its table passes. Automated checks go in
`infra/k8s/tests/kN.sh` (one PASS/FAIL line per check); code changes keep the backend and
kirana-ai test suites green. Results are recorded in `docs/stage-10.md` (K1–K3) and
`docs/stage-14.md` (K4–K10).

## K1. Probes and limits
| Test | How | Pass when |
|---|---|---|
| Readiness | scale web 1 → 3 while a loop calls `/products` | 0 failed requests (shutdown-side errors are K3) |
| Liveness | freeze the JVM from the node (`kill -STOP` on the host PID) | out of the Service within ~15 s, restarted within ~60 s |
| Limits | `kubectl describe` | every pod has requests and limits; JVM heap fits the limit |
| Drill: OOMKilled | memory limit too low | `OOMKilled`, exit 137 in `describe` |
| Drill: CrashLoopBackOff | typo in the worker's database host | `CrashLoopBackOff`, cause in `logs --previous` |

## K2. Everything in the cluster + Gateway
| Test | How | Pass when |
|---|---|---|
| Routing | curl `/`, `/api/products`, `/ai/health` through the Gateway | 200 / 200 / 200 |
| Full flow | login → cart → order → pay → shipped | order PAID with a shipment id |
| AI chat | ask a question | answer streams (SSE through nginx + Gateway) |
| No port-forwards | `pgrep -f "kubectl port-forward"` | none; the shop works in the browser |
| Restart survives | restart web during use | the browser keeps working |

## K3. CI + rollouts
| Test | How | Pass when |
|---|---|---|
| CI | push a branch | Actions green; image `:<sha>` in GHCR |
| Deploy by SHA | `kubectl set image ...:<sha>` | pods run that SHA; `rollout history` shows the change cause |
| Zero-downtime rollout | load loop during a rollout | 0 failed requests; old pods end `Completed`, not `Error` |
| Bad deploy + undo | deploy a broken SHA, then `rollout undo` | errors appear, undo restores, SHA → commit visible |
| Flyway | new migration while old pods run | old pods keep working |

## K4. Traffic generator
| Test | How | Pass when |
|---|---|---|
| Steady load | run 10 min | constant orders/payments; error rate ≈ 0 |
| Controls | change the rate in config | rate follows within a minute |

## K5. Structured logs + correlation
| Test | How | Pass when |
|---|---|---|
| JSON | every backend and kirana-ai line | parses as JSON with level, service, pod, trace_id |
| Across Kafka | one order, grep its trace_id | same trace_id in web (HTTP) → worker (relay) → worker (consumer) |
| Suites | existing + header-propagation tests | green |

## K6. Logs pipeline
| Test | How | Pass when |
|---|---|---|
| Ingestion | `{namespace="kirana"}` in Grafana | logs from every pod within ~10 s |
| By trace | `|= "<trace_id>"` | the whole order story, every pod |
| Kubernetes events | delete a pod, query after > 1 h | the event is still in Loki |
| Pod restart | restart a pod | earlier logs still searchable |

## K7. Metrics + dashboards
| Test | How | Pass when |
|---|---|---|
| Scraping | Prometheus targets | all `UP` |
| RED | traffic on | rate, errors, p95 per endpoint in Grafana |
| Outbox gauge | stop the worker | backlog rises; restart → drains |
| Kafka lag | stop the warehouse | lag on `orders.v1` grows |
| Breaker | payment-mock `down` | breaker OPEN on the dashboard |
| Memory trend | K1 OOM drill | memory climbs to the limit before the kill |

## K8. Tracing
| Test | How | Pass when |
|---|---|---|
| Spans | one checkout | HTTP, JDBC, Redis, Kafka spans across web and worker |
| Latency cause | Toxiproxy +500 ms on Redis | the slow Redis span is visible |
| Log ↔ trace | click a trace_id in Loki | opens the trace in Tempo |

## K9. Operability (lite, D93: no Alertmanager, no webhook)
| Test | How | Pass when |
|---|---|---|
| Alerts fire | each alert's fault | fires within its window (`ALERTS{alertstate="firing"}`) and resolves after the fix |
| No false alarms | 30 min normal traffic | 0 alerts |
| Runbooks | each alert | links to an existing runbook |
| Service catalog | compare with the cluster | every Service and dependency listed, none stale |

## K10. Incident lab (also the Phase 1 exit test)
| Test | How | Pass when |
|---|---|---|
| Per incident | inject → wait → restore | expected alert fires, evidence exists (logs / metrics / events / change), restore returns to green |
| Ground truth | each incident's file | root cause, expected evidence, runbook |
| Repeatable | run each twice | same signals both times |

**Phase 1 exit:** for every K10 incident, a human using only Grafana, `kubectl` and git finds the
root cause in under 15 minutes. If a human can't, the agent won't.
