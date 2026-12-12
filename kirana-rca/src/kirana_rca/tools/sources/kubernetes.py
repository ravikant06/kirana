"""ClusterSource backed by the Kubernetes API, as the read-only identity rca-reader.

On GKE the same code works against a GKE cluster: only the credentials differ (the Cloud Run
service account instead of a kubeconfig).
"""

import logging
from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException

from kirana_rca.core.settings import Settings

log = logging.getLogger(__name__)


def kube_api_client(settings: Settings) -> client.ApiClient:
    """Build a Kubernetes API client with the agent's identity.

    Input:  settings (KUBE_CONTEXT, KUBE_IMPERSONATE).
    Output: an ApiClient. In a pod: the ServiceAccount's own token (in-cluster config).
            On the Mac: the kubeconfig context, with every request sent as the read-only
            ServiceAccount (the Impersonate-User header).
    """
    # Where do the credentials come from: a kubeconfig context (Mac) or the pod (cluster)?
    if settings.kube_context:
        config.load_kube_config(context=settings.kube_context)
    else:
        config.load_incluster_config()

    api = client.ApiClient()
    # Act as the read-only identity even if the kubeconfig belongs to an admin.
    if settings.kube_impersonate:
        api.set_default_header("Impersonate-User", settings.kube_impersonate)
    return api


# kind → (API class, list method for a namespace, read method, namespaced?)
# Only kinds the read-only role may see. Secrets are deliberately absent.
_KINDS: dict[str, tuple[type, str, str, bool]] = {
    "Pod": (client.CoreV1Api, "list_namespaced_pod", "read_namespaced_pod", True),
    "Service": (client.CoreV1Api, "list_namespaced_service", "read_namespaced_service", True),
    "ConfigMap": (client.CoreV1Api, "list_namespaced_config_map", "read_namespaced_config_map", True),
    "PersistentVolumeClaim": (
        client.CoreV1Api,
        "list_namespaced_persistent_volume_claim",
        "read_namespaced_persistent_volume_claim",
        True,
    ),
    "Node": (client.CoreV1Api, "list_node", "read_node", False),
    "Deployment": (client.AppsV1Api, "list_namespaced_deployment", "read_namespaced_deployment", True),
    "ReplicaSet": (client.AppsV1Api, "list_namespaced_replica_set", "read_namespaced_replica_set", True),
    "StatefulSet": (client.AppsV1Api, "list_namespaced_stateful_set", "read_namespaced_stateful_set", True),
    "Job": (client.BatchV1Api, "list_namespaced_job", "read_namespaced_job", True),
    "CronJob": (client.BatchV1Api, "list_namespaced_cron_job", "read_namespaced_cron_job", True),
    "HorizontalPodAutoscaler": (
        client.AutoscalingV2Api,
        "list_namespaced_horizontal_pod_autoscaler",
        "read_namespaced_horizontal_pod_autoscaler",
        True,
    ),
    "Ingress": (client.NetworkingV1Api, "list_namespaced_ingress", "read_namespaced_ingress", True),
    "NetworkPolicy": (
        client.NetworkingV1Api,
        "list_namespaced_network_policy",
        "read_namespaced_network_policy",
        True,
    ),
}

SUPPORTED_KINDS = sorted(_KINDS)


class KubernetesClusterSource:
    """ClusterSource using the official Kubernetes Python client."""

    def __init__(self, settings: Settings) -> None:
        self.api = kube_api_client(settings)

    def list(self, kind: str, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        """List objects of one kind.

        Input:  kind (see SUPPORTED_KINDS), namespace (ignored for cluster-wide kinds), label selector.
        Output: the objects as plain dicts, like `kubectl get -o json`.
        """
        api_class, list_name, _, namespaced = self._kind(kind)
        api = api_class(self.api)
        # Namespaced kinds take the namespace as the first argument; cluster-wide ones don't.
        args = [namespace] if namespaced else []
        result = getattr(api, list_name)(*args, label_selector=label_selector)
        return [self.api.sanitize_for_serialization(item) for item in result.items]

    def get(self, kind: str, namespace: str, name: str) -> dict[str, Any] | None:
        """Read one object.

        Input:  kind, namespace, name.
        Output: the object as a dict, or None when it doesn't exist.
        """
        api_class, _, read_name, namespaced = self._kind(kind)
        api = api_class(self.api)
        args = [name, namespace] if namespaced else [name]
        try:
            obj = getattr(api, read_name)(*args)
        except ApiException as e:
            if e.status == 404:
                return None
            raise
        result: dict[str, Any] = self.api.sanitize_for_serialization(obj)
        return result

    @staticmethod
    def _kind(kind: str) -> tuple[type, str, str, bool]:
        """Input: a kind name. Output: its API entry. Raises ValueError for unsupported kinds."""
        if kind not in _KINDS:
            raise ValueError(f"unsupported kind {kind!r}; supported: {', '.join(SUPPORTED_KINDS)}")
        return _KINDS[kind]
