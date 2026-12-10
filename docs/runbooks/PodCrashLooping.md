# PodCrashLooping

**Means:** a container in `kirana` or `external` restarted more than twice in 15 min. Kubernetes
keeps restarting it with growing waits (CrashLoopBackOff).
**Users feel:** depends on the service (catalog); with 2 web replicas, maybe nothing yet. **Page.**

## Check

1. Which pod, and why did the last run end:
   ```bash
   kubectl get pods -n kirana -o wide | grep -v "Running.*0 "
   kubectl describe pod <pod> -n kirana | grep -A6 "Last State"      # Reason: Error / OOMKilled, Exit Code
   ```
   `OOMKilled` (exit 137) → [ContainerOOMKilled](ContainerOOMKilled.md).
2. The previous run's last lines (the crash is usually the last thing it logged):
   ```bash
   kubectl logs <pod> -n kirana --previous --tail=50
   ```
   Or Loki (kept after the pod is gone): `{namespace="kirana", pod="<pod>"}`.
3. Kubernetes' view: Loki `{job="kubernetes-events"} |= "<pod>"`: `BackOff`, `Unhealthy`
   (a probe failed: the app started but didn't answer `/actuator/health/liveness` in time).
4. What changed: `kubectl rollout history deploy/<name> -n kirana | tail -3`; ConfigMap or Secret
   edited? (`kubectl get cm backend-config -n kirana -o yaml`).

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Bad deploy (startup error) | crashes began at a rollout; an exception at startup | `infra/k8s/deploy.sh undo` |
| Bad config / missing secret | `Could not resolve placeholder`, `jwt`, `password` errors at startup | fix the ConfigMap / Secret, then `kubectl rollout restart deploy/<name> -n kirana` |
| Dependency down at startup | can't connect to Postgres / Kafka at boot | start the dependency; the pod recovers on its next restart |
| Liveness probe too strict | `Unhealthy` events, killed while starting under load | the probe settings in `infra/k8s/kirana/backend.yaml` |
| Out of memory | Last State OOMKilled | [ContainerOOMKilled](ContainerOOMKilled.md) |

## Related

Catalog: `kubernetes` and the pod's service. Usually with DeploymentReplicasMissing.
