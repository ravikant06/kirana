# ContainerOOMKilled

**Means:** a container restarted in the last 15 min and its last run ended with reason
`OOMKilled`: it used more memory than its limit, and the Linux kernel killed it (exit 137). The
app can't log this itself: the evidence is in Kubernetes (pod status, kube-state-metrics), not in
the app's logs (which just stop).
**Users feel:** that pod's in-flight requests fail; if it repeats, PodCrashLooping. **Ticket.**

## Check

1. Which pod, how close to the limit before it died (dashboard "Memory working set vs limit"):
   ```bash
   infra/k8s/promq 'max by (pod, reason) (kube_pod_container_status_last_terminated_reason{reason="OOMKilled"})'
   infra/k8s/promq 'sum by (pod) (container_memory_working_set_bytes{namespace="kirana", container!=""})'
   infra/k8s/promq 'max by (pod) (kube_pod_container_resource_limits{namespace="kirana", resource="memory"})'
   ```
2. Climbing steadily over hours = a leak. Jumping under load = the limit is too small for the work.
3. For the backend (Java): heap vs limit. The JVM gets `-XX:MaxRAMPercentage=55` of the limit
   (`JAVA_OPTS`, backend.yaml); the rest is metaspace, threads, buffers. If someone raised the
   percentage or lowered the limit, the heap plus the rest no longer fits.
   `infra/k8s/promq 'sum by (pod) (jvm_memory_used_bytes{application="kirana-backend", area="heap"})'`
4. What changed: `kubectl rollout history`, and `git log -p infra/k8s/kirana/backend.yaml` for
   limits / JAVA_OPTS.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Limit too low / heap % too high | memory at the limit line under normal load; a recent change to limits or JAVA_OPTS | undo the change (`deploy.sh undo`) or raise the limit |
| Memory leak | working set climbs for hours regardless of load | restart buys time; find the leak (heap dump) |
| Load spike | memory rose with requests/s | more replicas, or a bigger limit |

## Related

Catalog: `kubernetes`. Kubernetes events show only `BackOff` / `Killing`, not "OOM": use pod status
and kube-state-metrics (found in K6).
