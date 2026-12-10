#!/usr/bin/env bash
kubectl -n external delete job cache-warmup --ignore-not-found --wait=true >/dev/null
