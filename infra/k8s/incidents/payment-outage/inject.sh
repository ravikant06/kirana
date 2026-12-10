#!/usr/bin/env bash
# The payment gateway stops answering (503 on every call). Nothing in Kirana changes.
curl -sf -X POST http://localhost:8090/admin/mode -H 'Content-Type: application/json' -d '{"mode":"down"}' >/dev/null
