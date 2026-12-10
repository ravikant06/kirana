#!/usr/bin/env bash
curl -sf -X POST http://localhost:8090/admin/mode -H 'Content-Type: application/json' -d '{"mode":"normal"}' >/dev/null
