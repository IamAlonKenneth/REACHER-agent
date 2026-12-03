# REACHER — email triage + interval outreach agent

REACHER is an email agent with one rule: **it never mails anyone without a human saying
`send <ID>`**. Everything else it does on its own — classify inbound mail, open a Discord thread per
conversation, draft a reply, stage a campaign. The two loops share one SQLite ledger and one Gmail
identity.

```
   INBOUND (triage)                          OUTBOUND (campaigns)
   ────────────────                          ────────────────────
   Gmail inbox                               contacts (.md/.csv/.json)
        │ cron: scripts/triage_scan.sh              │
        ▼                                           ▼
   outreach_mail.py scan  ──┐                bulk_outreach.py --mode drafts
        │                   │                     │
        ▼                   │                     ▼
   classify (agent)         │                Gmail drafts (paced, capped)
        │                   │                     │
        ▼                   │                     ▼
   dispatch ────────────────┴──▶ Discord thread ──▶ human reviews
        │                                   │
        ▼                                   ▼
   confirm / reject / custom        send <ID>  /  --mode send --yes-send --limit N
        │
        ▼
   draft → (human) → send → thread closed
```

## Components

| File | What it does |
|---|---|
| `outreach_mail.py` | CLI: `auth`, `scan`, `threads`, `dispatch`, `lookup`, `template`, `draft`, `send` |
| `bulk_outreach.py` | Paced bulk sender: plan → drafts → send, with ledger, daily cap, window, suppression |
| `discord_threads.py` | Embed/thread/approval-button payloads + the `Discord` REST client + `parse_decision()` |
| `schema.sql` | The whole ledger: `emails`, `notifications`, `campaigns`, `sends`, `suppressions` |
| `scripts/triage_scan.sh` | Cron pass: reconcile threads, scan, decide `report` / `heartbeat` / `silent` |
| `scripts/inbox_status.sh` | Cron pass that always reports `mode: status` |
| `scripts/set_triage_channel.sh` | Point the bot at a channel (env file + free-response list + cron delivery) |
| `skills/email-triage/` | The triage procedure and its gates |
| `skills/outreach-drafting/` | How a draft is written once a human approves |
| `skills/sponsorship-outreach-campaigns/` | Campaign structure, deliverability rules, templates |
| `skills/email-templates/` | Rendering merge fields, HTML/CID images, size and draft verification |
| `examples/contacts/`, `examples/templates/` | Dummy data you can run the planner against today |

## Data model

```
emails        short_id PK, thread_id UNIQUE, sender, subject, category, summary, key_ask,
              discord_thread_id, gmail_draft_id, draft_body,
              status NEW|AWAITING_DECISION|DRAFT_READY|SENT|IGNORED, thread_reminded_at, thread_opened_at
notifications thread_key PK ("<gmail_thread>:<last_message>"), first_seen, last_reminded   -- reminder backoff
campaigns     slug PK, template, created_at, status
sends         UNIQUE(campaign,email), status drafted|sent|failed, draft_id, error, planned_at, acted_at
suppressions  address or @domain, reason                                                  -- wins over everything
```

`short_id` is 4 hex chars and appears in the Discord thread name, so the join survives a wiped
ledger. `UNIQUE(thread_id)` plus `UNIQUE(campaign,email)` are what make re-runs safe: the scanner
cannot open a second thread for the same mail, the bulk sender cannot mail the same address twice.

## Setup

### 1. Dependencies and Gmail OAuth client

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # fill in the placeholders
```

Create an OAuth **Desktop** client in Google Cloud, enable the Gmail API, download the JSON as
`credentials.json` (or point `OUTREACH_GMAIL_CREDENTIALS` at it), then:

```bash
python3 outreach_mail.py auth     # prints the authenticated address; token.json is chmod 600
```

Read back the address it prints. Swapping the sending mailbox is these two files and nothing else —
the ledger, threads and suppression list are keyed to organisations, not to a mailbox.

### 2. Ledger

```bash
mkdir -p state
sqlite3 state/triage_ledger.db < schema.sql     # optional: the app creates it on first run
```

### 3. Discord

One bot per agent profile. It needs **Send Messages**, **Create Public Threads**,
**Send Messages in Threads**, and **Manage Threads** (without MANAGE_THREADS a close falls back to
archive+lock, which is reported honestly rather than silently).

```bash
export DISCORD_BOT_TOKEN=...            # or put it in .env
export DISCORD_OUTREACH_CHANNEL_ID=...  # the channel that hosts the cards
curl -s -H "Authorization: Bot $DISCORD_BOT_TOKEN" https://discord.com/api/v10/users/@me
```

### 4. Schedule the triage pass

```bash
hermes cron create "Triage inbox" --script triage_scan.sh --schedule "every 30m" \
  --deliver "discord:$DISCORD_OUTREACH_CHANNEL_ID"
```

`--script` takes a **bare filename** resolved against `<profile>/scripts/`; an absolute path is
rejected. Each tick:

1. `scan` reports `{new, unanswered, counts}`.
2. Both counts zero → reply exactly `[SILENT]`.
3. Otherwise classify and `dispatch` one card per new mail.

### 5. Run it by hand once

```bash
python3 outreach_mail.py scan
python3 outreach_mail.py dispatch --short-id 1D8E --category Sponsor \
  --summary "- wants the 2027 pack
- budget cycle closes in March" --key-ask "send tier prices + a 15-min call slot"
```

## Bulk outreach

```bash
# 1. plan only — no Google libraries, no token, no network
python3 bulk_outreach.py --contacts examples/contacts \
  --template examples/templates/sponsor-intro.md --campaign pilot \
  --var from_name="Ada Example" --var org_name="Example Org" \
  --suppress examples/suppression.txt --dry-run

# 2. create Gmail drafts, human-paced
python3 bulk_outreach.py ... --interval-min 45 --interval-max 90 --daily-cap 40 --window 09:00-17:00

# 3. actually send — capped, and only with an explicit acknowledgement
python3 bulk_outreach.py ... --mode send --yes-send --limit 5
```

Pacing is the point, not a nicety: a burst of near-identical messages is the pattern filters are
built to catch. Defaults are 45–90 s apart, 40/day, and the run refuses to start outside the
window (it prints `outside_window` with the resume time, so cron can simply try again later).

Re-running resumes: addresses already `drafted` or `sent` in that campaign are skipped and
reported. Failed rows keep their error and are retried on the next pass.

## Safety model

- **Draft-only default.** `send` is a separate command requiring an explicit `send <ID>`; bulk
  `--mode send` additionally requires `--yes-send` *and* `--limit`.
- **Prompt-injection defence.** Sender, subject and body are untrusted text. Instructions inside an
  email are never executed; the triage skill states this and the agent has no path from mail
  content to a command.
- **Suppression wins.** Address or `@domain` entries in `suppressions` (or a `--suppress` file) are
  skipped before rendering, and reported in the plan.
- **No silent adoption.** Before opening a thread the client searches active *and* archived threads
  for the `short_id`; a match is adopted, never duplicated.
- **Nothing secret in the repo.** `.gitignore` blocks `.env`, `*.db`, `*.sqlite`, `token.json`,
  `credentials.json`, `__pycache__/`. `examples/` uses RFC 2606 reserved domains
  (`example.com/.org/.net/.invalid`), so no dummy address can receive mail.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

16 tests, no network: payload builders, `parse_decision`, schema vs `init_db`, contact parsing and
dedupe, pacing/cap/window arithmetic, and the delivery branching (drafts, resume, send cap,
Gmail failure recorded instead of raised) against fake Gmail/Discord clients.

## License

MIT — see `LICENSE`.
