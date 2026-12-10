#!/usr/bin/env bash
cd "$(dirname "$0")/../../../.."
infra/k8s/deploy.sh undo >/dev/null
