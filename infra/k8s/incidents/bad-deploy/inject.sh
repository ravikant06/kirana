#!/usr/bin/env bash
# A commit from branch incident/bad-deploy ("Orders: show the latest refund's status, not the
# first") is deployed by SHA. Its image was built by a manual CI run with tests skipped. The change
# throws on every order without refunds.
cd "$(dirname "$0")/../../../.."
git fetch -q origin incident/bad-deploy
infra/k8s/deploy.sh "$(git rev-parse origin/incident/bad-deploy)" >/dev/null
