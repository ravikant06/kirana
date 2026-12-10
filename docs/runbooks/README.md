# Runbooks

One page per alert (`infra/k8s/observability/alert-rules.yaml`, K9-lite, D93). Each alert's
`runbook` annotation is the path of its page here. Services, dependencies and where each one's
evidence lives: [`docs/service-catalog.yaml`](../service-catalog.yaml).

Every page has the same shape: **what it means**, **what users feel**, **check** (in order, with
the exact queries), **causes → fix**, **related**. Written for a person on call and for the RCA
agent, which follows the same steps with the same queries.

## Start here (any problem)

```bash
infra/k8s/promq 'ALERTS{alertstate="firing"}'               # what is firing now
kubectl get pods -A | grep -v Running                        # anything not running
kubectl rollout history deploy/backend-web -n kirana | tail -3   # what changed (CI SHA per deploy)
```

Grafana (http://localhost/grafana, admin / kirana-grafana): dashboard **Kirana overview**;
Explore → Loki `{namespace="kirana", level=~"WARN|ERROR"}`, Tempo `{ status = error }`,
`{job="kubernetes-events"}` for what Kubernetes did.

## Alerts

| Alert | Severity | Service | Page |
|---|---|---|---|
| CheckoutFailing | page | backend-web | [CheckoutFailing](CheckoutFailing.md) |
| BackendErrorRateHigh | page | backend-web | [BackendErrorRateHigh](BackendErrorRateHigh.md) |
| BackendLatencyHigh | page | backend-web | [BackendLatencyHigh](BackendLatencyHigh.md) |
| OutboxBacklogStuck | page | backend-worker | [OutboxBacklogStuck](OutboxBacklogStuck.md) |
| KafkaConsumerLagHigh | ticket | kafka | [KafkaConsumerLagHigh](KafkaConsumerLagHigh.md) |
| DeadLettersAppearing | ticket | kafka | [DeadLettersAppearing](DeadLettersAppearing.md) |
| CircuitBreakerOpen | ticket | backend-web | [CircuitBreakerOpen](CircuitBreakerOpen.md) |
| DbPoolSaturated | page | postgres | [DbPoolSaturated](DbPoolSaturated.md) |
| PodCrashLooping | page | kubernetes | [PodCrashLooping](PodCrashLooping.md) |
| ContainerOOMKilled | ticket | kubernetes | [ContainerOOMKilled](ContainerOOMKilled.md) |
| DeploymentReplicasMissing | page | kubernetes | [DeploymentReplicasMissing](DeploymentReplicasMissing.md) |
| ScrapeTargetDown | ticket | prometheus | [ScrapeTargetDown](ScrapeTargetDown.md) |

**page** = users are hurt now. **ticket** = degraded, or will hurt soon.

## Undo a bad deploy (used by several pages)

```bash
infra/k8s/deploy.sh undo        # rollout undo + "rollback from <sha>" in the history
```
