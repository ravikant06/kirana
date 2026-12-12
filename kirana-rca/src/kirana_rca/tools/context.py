"""ToolContext: everything a tool needs, passed in (never global).

A tool gets the data sources, the investigation's time window and the limits from here. Tests
build a ToolContext with fake sources; the agent and the MCP server build it with real ones
(`build_context`).
"""

from dataclasses import dataclass, field

from kirana_rca.core.settings import Settings
from kirana_rca.tools.models import TimeWindow
from kirana_rca.tools.sources.base import (
    ClusterSource,
    CodeSource,
    KnowledgeSource,
    LogSource,
    MetricSource,
    TraceSource,
)


@dataclass
class ToolContext:
    """What every tool receives.

    logs / metrics / traces / cluster / code / knowledge: the data sources (interfaces).
    window:        the default time window (the investigation's); a tool may be given another.
    namespaces:    namespaces to look at by default.
    knowledge_ref: the git ref to read code from when no SHA is given.
    max_chars:     upper bound on one tool result (characters).
    """

    logs: LogSource
    metrics: MetricSource
    traces: TraceSource
    cluster: ClusterSource
    code: CodeSource
    knowledge: KnowledgeSource
    window: TimeWindow = field(default_factory=lambda: TimeWindow.last(60))
    namespaces: list[str] = field(default_factory=lambda: ["kirana", "external"])
    knowledge_ref: str = "stage-10-docker"
    max_chars: int = 12000


def build_context(settings: Settings, window: TimeWindow | None = None) -> ToolContext:
    """Build a ToolContext with the real local adapters.

    Input:  settings (addresses, credentials, limits), optional time window (default: last 60 min).
    Output: a ToolContext ready for the tools.
    """
    # Imported here so that importing the tools package (e.g. in unit tests) needs no clients.
    from kirana_rca.tools.sources.github import GitHubCodeSource
    from kirana_rca.tools.sources.knowledge import FileKnowledgeSource, GitHubKnowledgeSource
    from kirana_rca.tools.sources.kubernetes import KubernetesClusterSource
    from kirana_rca.tools.sources.observability import (
        LokiLogSource,
        PrometheusMetricSource,
        TempoTraceSource,
    )

    auth, timeout = settings.basic_auth(), settings.http_timeout_seconds
    token = settings.github_token.get_secret_value() if settings.github_token else None
    code = GitHubCodeSource(settings.github_repo, token, timeout)

    # Catalog and runbooks: the checkout on the Mac, GitHub in a pod.
    knowledge: KnowledgeSource
    if settings.knowledge_source == "files":
        knowledge = FileKnowledgeSource(settings.repo_root)
    else:
        knowledge = GitHubKnowledgeSource(code, settings.knowledge_ref)

    return ToolContext(
        logs=LokiLogSource(settings.loki_url, auth, timeout),
        metrics=PrometheusMetricSource(settings.prometheus_url, auth, timeout),
        traces=TempoTraceSource(settings.tempo_url, auth, timeout),
        cluster=KubernetesClusterSource(settings),
        code=code,
        knowledge=knowledge,
        window=window or TimeWindow.last(60),
        namespaces=settings.namespaces,
        knowledge_ref=settings.knowledge_ref,
        max_chars=settings.tool_max_chars,
    )
