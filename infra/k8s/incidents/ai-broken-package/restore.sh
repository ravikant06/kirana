#!/usr/bin/env bash
source "$(dirname "$0")/../lib.sh"
for d in ai-api ai-worker ai-catalog; do restore_revision $d kirana; done
