#!/usr/bin/env bash
# Inbox triage pass: reconcile Discord threads, scan the inbox, and emit one JSON
# blob for the agent. Decides whether this tick is worth a message (heartbeat).
#
# Env:
#   REACHER_HOME        repo checkout (default: parent of this script's dir)
#   REACHER_PYTHON      interpreter with the Google libs (default: python3)
#   REACHER_STATE_DIR   heartbeat + ledger dir (default: $REACHER_HOME/state)
#   TRIAGE_HEARTBEAT_MINUTES  silent-pass interval (default 120)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REACHER_HOME="${REACHER_HOME:-$(cd "$HERE/.." && pwd)}"
PY="${REACHER_PYTHON:-python3}"
TOOL="$REACHER_HOME/outreach_mail.py"
STATE_DIR="${REACHER_STATE_DIR:-$REACHER_HOME/state}"
HEARTBEAT_MIN="${TRIAGE_HEARTBEAT_MINUTES:-120}"
STATE="$STATE_DIR/triage_heartbeat"

mkdir -p "$STATE_DIR"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

"$PY" "$TOOL" threads --min-age-hours 6 --reminder-hours 24 > "$TMP/threads.json" 2>/dev/null \
  || echo '{}' > "$TMP/threads.json"
"$PY" "$TOOL" scan --limit 40 --max-new 6 --max-pending 8 --min-age-hours 6 --reminder-hours 24 \
  > "$TMP/scan.json" 2>/dev/null || echo '{}' > "$TMP/scan.json"

"$PY" - "$TMP/threads.json" "$TMP/scan.json" "$STATE" "$HEARTBEAT_MIN" <<'PY'
import json, sys, time

t = json.load(open(sys.argv[1])) or {}
s = json.load(open(sys.argv[2])) or {}
state_path, heartbeat_min = sys.argv[3], float(sys.argv[4])

counts = s.get("counts", {}) or {}
events = bool(t.get("opened") or t.get("closed") or t.get("reminded"))
has_mail = bool(counts.get("new") or counts.get("unanswered"))

last = 0.0
try:
    last = float(open(state_path).read().strip() or 0)
except Exception:
    pass
due = (time.time() - last) >= heartbeat_min * 60

payload = {
    "threads": {
        "opened": [x for x in t.get("opened", []) if not x.get("adopted")],
        "adopted": [x for x in t.get("opened", []) if x.get("adopted")],
        "closed": t.get("closed", []),
        "reminded": t.get("reminded", []),
        "errors": t.get("errors", []),
    },
    "new": s.get("new", []),
    "unanswered": s.get("unanswered", []),
    "open_threads": s.get("open_threads", []),
    "counts": counts,
}
if has_mail or events:
    payload["mode"] = "report"
    open(state_path, "w").write(str(time.time()))
elif due:
    payload["mode"] = "heartbeat"
    open(state_path, "w").write(str(time.time()))
else:
    payload["mode"] = "silent"
print(json.dumps(payload, indent=2))
PY
