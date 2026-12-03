#!/usr/bin/env bash
# Point the triage bot at a channel: dispatch target + cron delivery + free-response list.
#
# usage: set_triage_channel.sh <channel_id> [--cron-id <id>] [--profile <name>]
#
# Env:
#   HERMES_HOME                    default ~/.hermes
#   DISCORD_FREE_RESPONSE_BASE     channel id(s) already in the free-response list (comma separated)
#   TRIAGE_CRON_ID                 cron job to re-point (optional; skipped when empty)
set -euo pipefail

usage() { echo "usage: $0 <channel_id> [--cron-id <id>] [--profile <name>]" >&2; }

ID="${1:-}"
[ -n "$ID" ] || { usage; exit 1; }
shift

CRON_ID="${TRIAGE_CRON_ID:-}"
PROFILE="${HERMES_PROFILE:-outreach}"
while [ $# -gt 0 ]; do
  case "$1" in
    --cron-id) CRON_ID="${2:?--cron-id needs an id}"; shift 2 ;;
    --profile) PROFILE="${2:?--profile needs a name}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

case "$ID" in *[!0-9]*) echo "channel id must be numeric" >&2; exit 1 ;; esac

ENVF="${HERMES_HOME:-$HOME/.hermes}/profiles/$PROFILE/.env"
mkdir -p "$(dirname "$ENVF")"
touch "$ENVF"

if grep -q '^DISCORD_OUTREACH_CHANNEL_ID=' "$ENVF"; then
  sed -i "s|^DISCORD_OUTREACH_CHANNEL_ID=.*|DISCORD_OUTREACH_CHANNEL_ID=$ID|" "$ENVF"
else
  printf '\nDISCORD_OUTREACH_CHANNEL_ID=%s\n' "$ID" >> "$ENVF"
fi

# The agent may only answer in channels listed here; keep the existing base list.
FREE_BASE="${DISCORD_FREE_RESPONSE_BASE:-}"
FREE_LIST="${FREE_BASE:+$FREE_BASE,}$ID"
hermes --profile "$PROFILE" config set discord.free_response_channels "$FREE_LIST" >/dev/null

if [ -n "$CRON_ID" ]; then
  hermes --profile "$PROFILE" cron edit "$CRON_ID" --deliver "discord:$ID" >/dev/null
  echo "cron deliver -> discord:$ID"
else
  echo "cron: skipped (pass --cron-id to re-point a job)"
fi

echo "dispatch -> $ID"
echo "free-response channels -> $FREE_LIST"
echo "NOTE: gateway restart needed for free_response_channels to take effect."
