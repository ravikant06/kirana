#!/usr/bin/env bash
# Someone scales the worker to 0 ("we only need the web pods"). No error is logged anywhere.
kubectl -n kirana scale deploy/backend-worker --replicas=0 >/dev/null
