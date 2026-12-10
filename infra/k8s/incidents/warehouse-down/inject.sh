#!/usr/bin/env bash
# The warehouse API disappears (0 pods). Paid orders can't be shipped.
kubectl -n external scale deploy/warehouse-mock --replicas=0 >/dev/null
