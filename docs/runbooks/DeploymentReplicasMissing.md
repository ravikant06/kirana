# DeploymentReplicasMissing

**Means:** a Deployment in `kirana` or `external` has had fewer ready replicas than it wants for
5 min. Pods are missing, not starting, or not passing readiness.
**Users feel:** reduced capacity; if ready = 0, that service is down (Envoy answers 503 for
backend-web / ai-api / frontend). **Page.**

## Check

1. Which, and the gap:
   ```bash
   kubectl get deploy -n kirana; kubectl get deploy -n external
   kubectl get pods -n kirana -o wide | grep -v "1/1 *Running"
   ```
2. Why the pods aren't ready, by pod status:
   - `Pending` → can't be scheduled: `kubectl describe pod <pod> -n kirana` → Events
     (`Insufficient memory/cpu`: the nodes are full).
   - `ImagePullBackOff` / `ErrImagePull` → the image doesn't exist or has no arm64 variant
     (`deploy.sh` checks both; a hand-edited image doesn't).
   - `CrashLoopBackOff` → [PodCrashLooping](PodCrashLooping.md).
   - `Running` but `0/1` → readiness probe failing: Loki `{job="kubernetes-events"} |= "Unhealthy"`.
3. A rollout stuck halfway? `kubectl rollout status deploy/<name> -n kirana`; history:
   `kubectl rollout history deploy/<name> -n kirana | tail -3`.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Bad image / bad deploy | ImagePullBackOff, or new pods crash while old ones still run | `infra/k8s/deploy.sh undo` |
| Not enough room on the nodes | Pending, `Insufficient memory` | free resources, or lower requests |
| Readiness failing | Running 0/1, Unhealthy events | the app can't serve: its logs, its dependencies |
| Node down | pods on one node `Unknown` / `Terminating` | `kubectl get nodes`; Docker Desktop / kind node container |

## Related

Catalog: `kubernetes` and the Deployment's service. Often with PodCrashLooping.
