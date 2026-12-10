#!/usr/bin/env bash
# A "cache warm-up" batch job starts and runs a slow Lua script on Redis over and over. Redis runs
# one command at a time, so every other client (the backend) waits behind it.
kind load docker-image redis:8 --name kirana >/dev/null 2>&1
kubectl apply -f - >/dev/null <<'YAML'
apiVersion: batch/v1
kind: Job
metadata:
  name: cache-warmup
  namespace: external
  labels: { app: cache-warmup }
spec:
  backoffLimit: 0
  template:
    metadata:
      labels: { app: cache-warmup }
    spec:
      restartPolicy: Never
      containers:
        - name: warmup
          image: redis:8
          imagePullPolicy: IfNotPresent
          command: ["sh", "-c"]
          args:
            - |
              echo "cache-warmup: scanning and re-scoring all keys with score.lua (batch 30000000)"
              while true; do
                redis-cli -h redis.kirana -p 6380 EVAL "local i=0 while i<30000000 do i=i+1 end return i" 0 >/dev/null
                sleep 0.1
              done
YAML
