"""Data sources: the interfaces (base.py) and their local adapters.

Rule: only this package talks to Loki, Prometheus, Tempo, Kubernetes and GitHub. Tools use the
interfaces in base.py, so an adapter can be swapped (e.g. Cloud Logging on GKE) without touching them.
"""
