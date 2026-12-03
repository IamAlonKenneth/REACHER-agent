#!/usr/bin/env bash
# Inbox status pass: reconcile threads, scan, and emit a status JSON blob.
# Same reads as triage_scan.sh, but always reports (mode: status) instead of
# deciding whether this tick is worth a message.
#
# Env:
#   REACHER_HOME       repo checkout (default: parent of this script's dir)
#   REACHER_PYTHON     interpreter with the Google libs (default: python3)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REACHER_HOME="${REACHER_HOME:-$(cd "$HERE/.." && pwd)}"
PY="${REACHER_PYTHON:-python3}"
TOOL="$REACHER_HOME/outreach_mail.py"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

"$PY" "$TOOL" threads --min-age-hours 6 --reminder-hours 24 > "$TMP/threads.json" 2>/dev/null \
  || echo '{}' > "$TMP/threads.json"
"$PY" "$TOOL" scan --limit 40 --max-new 6 --max-pending 8 --min-age-hours 6 --reminder-hours 24 \
  > "$TMP/scan.json" 2>/dev/null || echo '{}' > "$TMP/scan.json"

"$PY" - "$TMP/threads.json" "$TMP/scan.json" <<'PY'
import json, sys

t = json.load(open(sys.argv[1])) or {}
s = json.load(open(sys.argv[2])) or {}
c = s.get("counts", {}) or {}
print(json.dumps({
    "mode": "status",
    "inbox": {"unread": c.get("unread", s.get("inbox_unread", 0)),
              "open_threads": c.get("open_threads", 0),
              "new": c.get("new", 0),
              "unanswered": c.get("unanswered", 0)},
    "threads": {
        "opened": [x for x in t.get("opened", []) if not x.get("adopted")],
        "closed": t.get("closed", []),
        "reminded": t.get("reminded", []),
        "errors": t.get("errors", []),
    },
    "new": s.get("new", []),
    "unanswered": s.get("unanswered", []),
    "open_threads": s.get("open_threads", []),
}, indent=2))
PY
