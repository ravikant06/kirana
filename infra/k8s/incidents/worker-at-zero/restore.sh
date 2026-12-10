#!/usr/bin/env bash
kubectl -n kirana scale deploy/backend-worker --replicas=1 >/dev/null
kubectl -n kirana rollout status deploy/backend-worker --timeout=240s >/dev/null
