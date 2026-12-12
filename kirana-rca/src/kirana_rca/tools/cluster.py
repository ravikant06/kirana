"""Tools that read Kubernetes state: get_workloads, get_changes, get_resource."""

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from kirana_rca.tools.common import WindowArgs, hhmm, in_window, parse_k8s_time, service_entry, window
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.sources.kubernetes import SUPPORTED_KINDS

CHANGE_CAUSE = "kubernetes.io/change-cause"
# "Scaled up replica set backend-web-6df65fb98c from 0 to 2"
_SCALE_STEP = re.compile(r"Scaled (?P<dir>up|down) replica set (?P<rs>\S+) from (?P<from>\d+) to (?P<to>\d+)")
REVISION = "deployment.kubernetes.io/revision"

# --- get_workloads ----------------------------------------------------------------------------


class GetWorkloadsInput(BaseModel):
    service: str | None = Field(
        None,
        description="A catalog service, e.g. 'backend-worker'. Omit for an overview of every deployment.",
    )


def get_workloads(ctx: ToolContext, args: GetWorkloadsInput) -> ToolResult:
    """The Kubernetes state of one service, or an overview of all deployments.

    Input:  ctx, args.service (optional).
    Output: with a service: its deployment (wanted / ready / updated, rollout state, image,
            change-cause, revision, limits) and its pods (phase, ready, restarts, why the last
            container ended, what it's waiting on). Without: one line per deployment, unhealthy first.
    """
    if args.service is None:
        return _overview(ctx)

    entry = service_entry(ctx, args.service)
    if entry.get("kind") != "deployment":
        # Postgres, Kafka, Gemini... live outside the cluster: say so instead of failing.
        where = entry.get("where", "outside the cluster")
        return ToolResult(
            tool="get_workloads",
            summary=f"{args.service} is {entry.get('kind')} ({where}): no Kubernetes workload; check its metrics and logs",
            data={"service": args.service, "kind": entry.get("kind")},
        )

    namespace, name = entry["deployment"].split("/", 1)
    deployment = ctx.cluster.get("Deployment", namespace, name)
    if deployment is None:
        return ToolResult(tool="get_workloads", summary=f"deployment {namespace}/{name} not found", data={})

    # The pods that belong to it (by the deployment's own label selector).
    labels = deployment["spec"]["selector"].get("matchLabels", {})
    selector = ",".join(f"{k}={v}" for k, v in labels.items())
    pods = [_pod_row(p) for p in ctx.cluster.list("Pod", namespace, selector)]

    dep = _deployment_row(deployment)
    unhealthy = [p for p in pods if not p["ready"] or p["waiting"]]
    summary = (
        f"{namespace}/{name}: wanted {dep['wanted']}, ready {dep['ready']}, updated {dep['updated']}; "
        f"rollout: {dep['rollout']}; {len(unhealthy)} of {len(pods)} pods not ready"
    )
    if unhealthy:
        p = unhealthy[0]
        summary += f" (e.g. {p['name']}: {p['waiting'] or p['phase']}, last exit {p['last_exit'] or 'none'})"
    return ToolResult(tool="get_workloads", summary=summary, data={"deployment": dep, "pods": pods})


def _overview(ctx: ToolContext) -> ToolResult:
    """One row per deployment in ctx.namespaces, the ones needing attention first.

    Input:  ctx.
    Output: ToolResult: each deployment's wanted / ready / rollout, flagged when not healthy OR
            scaled to 0. "Wanted 0, ready 0" looks healthy but means the service isn't running at
            all (the worker-at-zero incident), so it is called out separately.
    """
    rows = []
    for namespace in ctx.namespaces:
        for d in ctx.cluster.list("Deployment", namespace):
            row = _deployment_row(d)
            row["scaled_to_zero"] = row["wanted"] == 0
            row["healthy"] = (
                row["ready"] == row["wanted"] and row["rollout"] == "complete" and not row["scaled_to_zero"]
            )
            rows.append(row)
    rows.sort(key=lambda r: (r["healthy"], r["name"]))

    unhealthy = [r for r in rows if not r["healthy"] and not r["scaled_to_zero"]]
    zero = [r for r in rows if r["scaled_to_zero"]]
    # The summary: counts, then which ones need attention and why.
    summary = f"{len(rows)} deployments, {len(unhealthy)} not healthy"
    if unhealthy:
        summary += ": " + "; ".join(
            f"{r['name']} {r['ready']}/{r['wanted']} ({r['rollout']})" for r in unhealthy[:5]
        )
    if zero:
        summary += f"; scaled to 0 (not running at all): {', '.join(r['name'] for r in zero)}"
    return ToolResult(tool="get_workloads", summary=summary, data={"deployments": rows})


def _deployment_row(d: dict[str, Any]) -> dict[str, Any]:
    """Input: a Deployment object. Output: the fields that matter for diagnosis."""
    spec, status, meta = d.get("spec", {}), d.get("status", {}), d["metadata"]
    wanted = spec.get("replicas", 0)
    ready, updated = status.get("readyReplicas", 0), status.get("updatedReplicas", 0)

    # Rollout state: the Progressing condition says whether a rollout is stuck.
    progressing: dict[str, Any] = next(
        (c for c in status.get("conditions", []) if c["type"] == "Progressing"), {}
    )
    if progressing.get("reason") == "ProgressDeadlineExceeded":
        rollout = "stuck (progress deadline exceeded)"
    elif updated < wanted or ready < wanted:
        rollout = "in progress or stuck (new pods not ready)"
    else:
        rollout = "complete"

    containers = spec.get("template", {}).get("spec", {}).get("containers", [])
    return {
        "name": f"{meta['namespace']}/{meta['name']}",
        "wanted": wanted,
        "ready": ready,
        "updated": updated,
        "rollout": rollout,
        "revision": meta.get("annotations", {}).get(REVISION, ""),
        "change_cause": meta.get("annotations", {}).get(CHANGE_CAUSE, ""),
        "images": [c.get("image", "") for c in containers],
        "limits": {c["name"]: c.get("resources", {}).get("limits", {}) for c in containers},
    }


def _pod_row(p: dict[str, Any]) -> dict[str, Any]:
    """Input: a Pod object. Output: phase, readiness, restarts, why the last container ended, what it waits on."""
    statuses = p.get("status", {}).get("containerStatuses", []) or []
    restarts = sum(s.get("restartCount", 0) for s in statuses)
    ready = bool(statuses) and all(s.get("ready") for s in statuses)

    # What the container is waiting on now (CrashLoopBackOff, ImagePullBackOff...) and how it last ended.
    waiting, last_exit = "", ""
    for s in statuses:
        if w := s.get("state", {}).get("waiting"):
            waiting = w.get("reason", "")
        if t := s.get("lastState", {}).get("terminated"):
            last_exit = f"{t.get('reason', '')} (exit {t.get('exitCode', '?')}) at {hhmm(parse_k8s_time(t.get('finishedAt')))}"
    return {
        "name": p["metadata"]["name"],
        "phase": p.get("status", {}).get("phase", ""),
        "ready": ready,
        "restarts": restarts,
        "waiting": waiting,
        "last_exit": last_exit,
        "node": p.get("spec", {}).get("nodeName", ""),
        "started": hhmm(parse_k8s_time(p.get("status", {}).get("startTime"))),
    }


# --- get_changes ------------------------------------------------------------------------------


class GetChangesInput(WindowArgs):
    """Only the window (start/end, minutes_back, or the investigation's)."""


def get_changes(ctx: ToolContext, args: GetChangesInput) -> ToolResult:
    """What changed recently: the first question of every RCA.

    Input:  ctx, args (the window: start/end, minutes_back, or the investigation's).
    Output: ToolResult: a timeline (oldest first) of rollouts (revision, image, change-cause),
            scaling (from Kubernetes events), ConfigMap edits and new Jobs, in ctx.namespaces.
    """
    w = window(ctx, args)
    changes: list[dict[str, Any]] = []

    replica_sets: dict[str, dict[str, Any]] = {}  # "ns/name" -> revision, images, change-cause
    new_replica_sets: set[str] = set()  # created in the window: their scaling is part of a rollout

    for namespace in ctx.namespaces:
        # Rollouts: a new ReplicaSet is created for every new pod template (image, env, limits...).
        for rs in ctx.cluster.list("ReplicaSet", namespace):
            meta = rs["metadata"]
            replica_sets[f"{namespace}/{meta['name']}"] = {
                "revision": meta.get("annotations", {}).get(REVISION, "?"),
                "images": [c["image"] for c in rs["spec"]["template"]["spec"].get("containers", [])],
                "change_cause": meta.get("annotations", {}).get(CHANGE_CAUSE, ""),
            }
            created = parse_k8s_time(meta.get("creationTimestamp"))
            if not in_window(created, w):
                continue
            new_replica_sets.add(f"{namespace}/{meta['name']}")
            owner = next(
                (o["name"] for o in meta.get("ownerReferences", []) if o["kind"] == "Deployment"),
                meta["name"],
            )
            images = [c["image"] for c in rs["spec"]["template"]["spec"].get("containers", [])]
            changes.append(
                {
                    "time": created,
                    "kind": "rollout",
                    "object": f"{namespace}/{owner}",
                    "detail": f"revision {meta.get('annotations', {}).get(REVISION, '?')}, image {', '.join(images)}",
                    "change_cause": meta.get("annotations", {}).get(CHANGE_CAUSE, ""),
                }
            )

        # ConfigMap edits: the newest time in managedFields is the last write.
        for cm in ctx.cluster.list("ConfigMap", namespace):
            times = [parse_k8s_time(f.get("time")) for f in cm["metadata"].get("managedFields", []) or []]
            last = max((t for t in times if t), default=None)
            if in_window(last, w):
                changes.append(
                    {
                        "time": last,
                        "kind": "configmap",
                        "object": f"{namespace}/{cm['metadata']['name']}",
                        "detail": "edited",
                        "change_cause": "",
                    }
                )

        # New Jobs: batch work that started (and may be loading a shared dependency).
        for job in ctx.cluster.list("Job", namespace):
            created = parse_k8s_time(job["metadata"].get("creationTimestamp"))
            if in_window(created, w):
                status = job.get("status", {})
                state = (
                    "running"
                    if status.get("active")
                    else ("succeeded" if status.get("succeeded") else "failed or pending")
                )
                changes.append(
                    {
                        "time": created,
                        "kind": "job",
                        "object": f"{namespace}/{job['metadata']['name']}",
                        "detail": f"started, {state}",
                        "change_cause": "",
                    }
                )

    # Scaling and rollbacks, from Kubernetes events (they create no object we could list):
    # - a scale step of a ReplicaSet created in the window is part of that rollout: skipped;
    # - an OLD ReplicaSet scaled up from 0 is a rollback (`rollout undo` re-activates it);
    # - anything else is plain scaling (`kubectl scale`, or a rollout's old side scaling down).
    query = '{job="kubernetes-events", namespace=~"' + "|".join(ctx.namespaces) + '"} |= "ScalingReplicaSet"'
    for line in ctx.logs.query(query, w.start, w.end, 200):
        try:
            event = json.loads(line.line)
        except json.JSONDecodeError:
            continue
        namespace = line.labels.get("namespace", "")
        step = _SCALE_STEP.search(event.get("msg", ""))
        rs_key = f"{namespace}/{step.group('rs')}" if step else ""

        if rs_key in new_replica_sets:
            continue  # one step of a rollout already listed above
        if step and step.group("dir") == "up" and step.group("from") == "0" and rs_key in replica_sets:
            old_rs = replica_sets[rs_key]
            changes.append(
                {
                    "time": line.time,
                    "kind": "rollback",
                    "object": f"{namespace}/{event.get('name', '')}",
                    "detail": f"re-activated an earlier ReplicaSet: revision {old_rs['revision']}, image {', '.join(old_rs['images'])}",
                    "change_cause": old_rs["change_cause"],
                }
            )
            continue
        changes.append(
            {
                "time": line.time,
                "kind": "scaling",
                "object": f"{namespace}/{event.get('name', '')}",
                "detail": event.get("msg", ""),
                "change_cause": "",
            }
        )

    changes.sort(key=lambda c: c["time"])
    rows = [{**c, "time": hhmm(c["time"])} for c in changes]
    notes = [
        f"window: {hhmm(w.start)} to {hhmm(w.end)}",
        "Secrets are not visible to the agent (no access by design)",
    ]
    if not rows:
        return ToolResult(
            tool="get_changes", summary="no changes in the window", data={"changes": []}, notes=notes
        )
    latest = "; ".join(f"{r['time'][11:16]} {r['kind']} {r['object']}" for r in rows[-4:])
    return ToolResult(
        tool="get_changes",
        summary=f"{len(rows)} changes; latest: {latest}",
        data={"changes": rows},
        notes=notes,
    )


# --- get_resource -----------------------------------------------------------------------------

# Bookkeeping fields that make objects long and say nothing about a problem.
_NOISE_METADATA = ("managedFields", "uid", "resourceVersion", "generation", "selfLink")
_LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"


class GetResourceInput(BaseModel):
    kind: str = Field(description=f"One of: {', '.join(SUPPORTED_KINDS)}.")
    name: str = Field(description="The object's name.")
    namespace: str = Field("kirana", description="Its namespace (ignored for Node).")


def get_resource(ctx: ToolContext, args: GetResourceInput) -> ToolResult:
    """Fallback for anything the other tools don't cover: one Kubernetes object, cleaned.

    Input:  ctx, args (kind from an allowlist, name, namespace). Secrets are not an allowed kind.
    Output: ToolResult with the object minus bookkeeping fields (redacted and size-limited by
            the runner).
    """
    # The allowlist is enforced HERE, whatever the data source: a different adapter must not be
    # able to hand out Secrets (defence in depth; the read-only role also denies them).
    if args.kind not in SUPPORTED_KINDS:
        raise ValueError(f"unsupported kind {args.kind!r}; supported: {', '.join(SUPPORTED_KINDS)}")

    obj = ctx.cluster.get(args.kind, args.namespace, args.name)
    if obj is None:
        return ToolResult(
            tool="get_resource", summary=f"{args.kind} {args.namespace}/{args.name} not found", data={}
        )

    # Remove noise: bookkeeping metadata and the copy of the whole object kubectl keeps.
    meta = obj.get("metadata", {})
    for key in _NOISE_METADATA:
        meta.pop(key, None)
    meta.get("annotations", {}).pop(_LAST_APPLIED, None)

    return ToolResult(
        tool="get_resource",
        summary=f"{args.kind} {args.namespace}/{args.name}",
        data={"object": obj},
    )
