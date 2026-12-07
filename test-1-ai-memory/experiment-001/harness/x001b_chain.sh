#!/bin/bash
# 001b overnight chain: wait for the running P2 runner; continue ONLY if the pre-registered analysis says P2 is
# complete; then P3 (Freehand+ on ranks 16-25), then P4 (repeats of ranks 16-23, both harnesses) only if more
# than 20% of the 18 h budget remains; then the final analysis and the exports. Every stage's status is checked;
# the chain ends with CHAIN DONE (exit 0) or CHAIN FAILED <stage> (exit 1). Nothing here changes a rule.
# Usage: x001b_chain.sh <p2_runner_pid>
set -u
cd "$HOME/x001" || exit 1
RUN=".venv/bin/python harness/x001_run.py --experiment 001b"
ANALYZE=".venv/bin/python harness/x001_analyze.py --experiment 001b --phase p2 --ranks 16-87 --models glm47f --gbp-per-kwh 0.25 --gbp-per-gpu-hour 0.80"
DEADLINE="2026-12-04T13:07:57+00:00"
DEADLINE_EPOCH=$(date -d "$DEADLINE" +%s)
BUDGET_S=$((18 * 3600))
log() { echo "{\"kind\": \"chain\", \"utc\": \"$(date -u +%FT%TZ)\", \"msg\": \"$*\"}" >> runs-001b.out; }
fail() { log "CHAIN FAILED $*"; exit 1; }
p2_complete() {  # $1 = analysis json; true only if every model in it has status complete
  python3 - "$1" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("models") and all(m.get("status") == "complete" for m in d["models"].values()) else 1)
EOF
}

P2PID="$1"
log "waiting for P2 runner pid $P2PID"
while kill -0 "$P2PID" 2>/dev/null; do sleep 30; done
log "P2 runner exited"
mkdir -p 001b
$ANALYZE --out 001b/analysis-p2-gate.json > /dev/null 2>> runs-001b.out || fail "p2-analysis rc=$?"
p2_complete 001b/analysis-p2-gate.json || fail "p2-incomplete (see 001b/analysis-p2-gate.json)"
log "P2 complete per the pre-registered gate"

log "starting P3 (freehandplus, ranks 16-25)"
$RUN --phase p3 --ranks 16-25 --models glm47f --harnesses freehandplus --concurrency 6 --subblocks 1 \
     --deadline "$DEADLINE" --reserve-per-wave-sec 886.4 >> runs-001b.out 2>&1 || fail "p3 rc=$?"
log "P3 done"

LEFT=$((DEADLINE_EPOCH - $(date +%s)))
if [ "$LEFT" -gt $((BUDGET_S / 5)) ]; then
  log "starting P4 (repeats, ranks 16-23), ${LEFT}s left"
  $RUN --phase p4 --ranks 16-23 --models glm47f --harnesses freehand,opencode --concurrency 6 --subblocks 1 \
       --deadline "$DEADLINE" --reserve-per-wave-sec 886.4 >> runs-001b.out 2>&1 || fail "p4 rc=$?"
  log "P4 done"
else
  log "P4 skipped: only ${LEFT}s of budget left (needs > $((BUDGET_S / 5))s)"
fi

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
$ANALYZE --out "001b/analysis-p2-$STAMP.json" > /dev/null 2>> runs-001b.out || fail "final-analysis rc=$?"
p2_complete "001b/analysis-p2-$STAMP.json" || fail "final-analysis-incomplete"
log "analysis -> 001b/analysis-p2-$STAMP.json"
.venv/bin/python harness/x001_export.py --experiment 001b --out "export-001b-$STAMP" >> runs-001b.out 2>&1 || fail "export-001b rc=$?"
.venv/bin/python harness/x001_export.py --experiment 001 --out "export-001-$STAMP" --phases pilot >> runs-001b.out 2>&1 || fail "export-001 rc=$?"
log "CHAIN DONE stamp=$STAMP"
exit 0
