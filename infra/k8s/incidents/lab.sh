#!/usr/bin/env bash
# The incident lab (K10, D94): break Kirana in a known way, and know the right answer.
#
#   infra/k8s/incidents/lab.sh list                  the incidents, one line each
#   infra/k8s/incidents/lab.sh inject  <id>          break it (records the start time in runs/)
#   infra/k8s/incidents/lab.sh verify  <id>          is each piece of evidence in the answer key visible?
#   infra/k8s/incidents/lab.sh restore <id>          put it back exactly
#   infra/k8s/incidents/lab.sh status                incidents injected and not restored
#
# Each incident is a folder: inject.sh, restore.sh, ground-truth.yaml (the answer key: the
# question a person would ask, the root cause, the evidence a correct answer cites, with a check
# command each, wrong answers, the fix to propose). Phase 2's eval harness: inject → wait
# `symptoms_after` → ask the agent `question` → grade its answer against the key → restore.
#
# One incident at a time: evidence from two would mix. Runs are recorded in runs/ (not in git).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib.sh"
RUNS="$HERE/runs"; mkdir -p "$RUNS"
cmd=${1:-list}; id=${2:-}

need_id() {
  [ -n "$id" ] && [ -f "$HERE/$id/ground-truth.yaml" ] || { echo "unknown incident '$id' (lab.sh list)"; exit 2; }
}
field() {   # field <id> <dotted.key>
  python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1]))
for k in sys.argv[2].split("."): d=d[k]
print(d)' "$HERE/$1/ground-truth.yaml" "$2"
}

case "$cmd" in
  list)
    for d in "$HERE"/*/; do
      i=$(basename "$d"); [ -f "$d/ground-truth.yaml" ] || continue
      printf "%-22s %-18s %s\n" "$i" "$(field "$i" root_cause.category)" "$(field "$i" title)"
    done ;;
  status)
    ls "$RUNS"/*.active 2>/dev/null | sed 's|.*/||; s|.active||' || true
    [ -n "$(ls "$RUNS"/*.active 2>/dev/null)" ] || echo "nothing injected" ;;
  inject)
    need_id
    active=$(ls "$RUNS"/*.active 2>/dev/null | head -1)
    [ -z "$active" ] || { echo "already injected: $(basename "$active" .active). Restore it first."; exit 1; }
    export RUN_DIR="$RUNS/$id-$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$RUN_DIR"
    date -u +%FT%TZ > "$RUN_DIR/started_at"
    echo "$RUN_DIR" > "$RUNS/$id.active"
    echo "[$(date +%T)] inject $id: $(field "$id" title)"
    bash "$HERE/$id/inject.sh" || { echo "inject failed; run: lab.sh restore $id"; exit 1; }
    echo "[$(date +%T)] injected. Symptoms in ~$(field "$id" inject.symptoms_after). Question for the agent:"
    echo "    \"$(field "$id" question)\"" ;;
  restore)
    need_id
    export RUN_DIR; RUN_DIR=$(cat "$RUNS/$id.active" 2>/dev/null || ls -d "$RUNS/$id-"* 2>/dev/null | tail -1)
    echo "[$(date +%T)] restore $id"
    bash "$HERE/$id/restore.sh" && { date -u +%FT%TZ > "$RUN_DIR/restored_at"; rm -f "$RUNS/$id.active"; echo "[$(date +%T)] restored"; } ;;
  verify)
    need_id
    python3 - "$HERE/$id/ground-truth.yaml" > "$RUNS/.checks" <<'EOF'
import sys, yaml
for e in yaml.safe_load(open(sys.argv[1]))["evidence"]:
    print(e["what"].replace("\t", " ").replace("\n", " ") + "\t" + e["check"].replace("\n", " "))
EOF
    pass=0; fail=0
    while IFS=$'\t' read -r what check; do
      if (eval "$check") >/dev/null 2>&1; then echo "SEEN     $what"; pass=$((pass+1)); else echo "MISSING  $what"; fail=$((fail+1)); fi
    done < "$RUNS/.checks"
    rm -f "$RUNS/.checks"
    echo; echo "$id: $pass of $((pass+fail)) pieces of evidence visible"
    [ $fail -eq 0 ] ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
