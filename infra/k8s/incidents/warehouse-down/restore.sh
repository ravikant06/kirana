#!/usr/bin/env bash
kubectl -n external scale deploy/warehouse-mock --replicas=1 >/dev/null
kubectl -n external rollout status deploy/warehouse-mock --timeout=120s >/dev/null
