#!/usr/bin/env python3
"""REACHER — interval bulk outreach.

Sends (or drafts) a template to a contact list at a human pace, with a ledger so
a re-run never mails the same person twice.

Design rules, in order of importance:
  1. Drafts by default. `--send` additionally requires `--yes-send` and `--limit`.
  2. One row per (campaign, email) in the ledger; re-running is how you resume.
  3. Pacing is explicit: random delay between --interval-min/--interval-max,
     a --daily-cap, and an optional --window so nothing goes out at 03:00.
  4. Suppression wins over everything: an address or domain on the list is
     skipped and reported, never mailed.
  5. `--dry-run` needs no Google libraries, no token and no network. It prints
     the exact plan, timestamps included.

Examples
--------
  # plan only
  ./bulk_outreach.py --contacts examples/contacts --template examples/templates/sponsor-intro.md \
      --campaign pilot --var from_name="Ada Example" --dry-run

  # create Gmail drafts (default mode)
  ./bulk_outreach.py --contacts examples/contacts --template examples/templates/sponsor-intro.md \
      --campaign pilot --var from_name="Ada Example"

  # actually send, at most 5 in this pass
  ./bulk_outreach.py ... --send --yes-send --limit 5
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

DEFAULT_DB = os.environ.get("REACHER_DB") or os.path.join(
    os.environ.get("REACHER_STATE_DIR") or "state", "triage_ledger.db"
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
FIELD_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


# --------------------------------------------------------------------------- io

def init_ledger(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS campaigns (
            slug        TEXT PRIMARY KEY,
            template    TEXT,
            created_at  TEXT,
            status      TEXT DEFAULT 'active'
        );
        CREATE TABLE IF NOT EXISTS sends (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign    TEXT NOT NULL,
            email       TEXT NOT NULL,
            name        TEXT,
            company     TEXT,
            subject     TEXT,
            status      TEXT NOT NULL,          -- drafted | sent | failed
            draft_id    TEXT,
            error       TEXT,
            planned_at  TEXT,
            acted_at    TEXT,
            UNIQUE (campaign, email)
        );
        CREATE TABLE IF NOT EXISTS suppressions (
            target      TEXT PRIMARY KEY,        -- address or @domain
            reason      TEXT,
            created_at  TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_sends_campaign_status ON sends (campaign, status);
        """
    )
    conn.commit()
    return conn


def load_suppressions(conn, extra_files):
    targets = {r[0].lower() for r in conn.execute("SELECT target FROM suppressions")}
    for path in extra_files or []:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip().lower()
                if line and not line.startswith("#"):
                    targets.add(line)
    return targets


def is_suppressed(email, targets):
    email = email.lower()
    domain = "@" + email.split("@", 1)[1] if "@" in email else ""
    return email in targets or (domain and domain in targets)


# ------------------------------------------------------------------- contacts

def _frontmatter(text):
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip().strip('"').strip("'")
            body = parts[2]
    return meta, body


def _contact_from_mapping(row, source):
    email = (row.get("email") or row.get("e-mail") or "").strip()
    if not EMAIL_RE.match(email):
        return None, f"{source}: invalid or missing email"
    name = (row.get("name") or "").strip()
    return {
        "email": email.lower(),
        "name": name,
        "first_name": (row.get("first_name") or name.split(" ")[0] if name else "").strip(),
        "company": (row.get("company") or row.get("org") or "").strip(),
        "tags": (row.get("tags") or "").strip(),
        "source": source,
    }, None


def load_contacts(path):
    """Read a file or directory of .md / .csv / .json contact records.

    Markdown examples ship in examples/contacts; the pipeline only needs the
    frontmatter keys email, name, company.
    """
    p = Path(path)
    files = []
    if p.is_dir():
        for ext in ("*.md", "*.csv", "*.json"):
            files += sorted(p.rglob(ext))
    elif p.exists():
        files = [p]
    else:
        raise SystemExit(f"contacts not found: {path}")

    out, problems = [], []
    for f in files:
        if f.suffix.lower() == ".md":
            meta, _ = _frontmatter(f.read_text(encoding="utf-8"))
            row, err = _contact_from_mapping(meta, f.name)
        elif f.suffix.lower() == ".csv":
            with open(f, newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            for i, r in enumerate(rows, start=2):
                row, err = _contact_from_mapping({k.lower(): v for k, v in r.items()}, f"{f.name}:{i}")
                if row:
                    out.append(row)
                else:
                    problems.append(err)
            continue
        elif f.suffix.lower() == ".json":
            data = json.loads(f.read_text(encoding="utf-8"))
            for i, r in enumerate(data if isinstance(data, list) else data.get("contacts", [])):
                row, err = _contact_from_mapping({k.lower(): v for k, v in r.items()}, f"{f.name}[{i}]")
                if row:
                    out.append(row)
                else:
                    problems.append(err)
            continue
        else:
            problems.append(f"{f.name}: unsupported extension")
            continue

        if row:
            out.append(row)
        else:
            problems.append(err)

    seen, deduped = set(), []
    for c in out:
        if c["email"] in seen:
            problems.append(f"{c['source']}: duplicate {c['email']} (kept first)")
            continue
        seen.add(c["email"])
        deduped.append(c)
    return deduped, problems


# ------------------------------------------------------------------- template

def load_template(path):
    meta, body = _frontmatter(Path(path).read_text(encoding="utf-8"))
    subject = meta.get("subject", "")
    if not subject:
        raise SystemExit(f"template {path} has no 'subject:' frontmatter")
    return subject, body.strip("\n")


def render(text, ctx):
    missing = []

    def sub(m):
        key = m.group(1)
        val = ctx.get(key)
        if val in (None, ""):
            missing.append(key)
            return m.group(0)
        return str(val)

    return FIELD_RE.sub(sub, text), sorted(set(missing))


# --------------------------------------------------------------------- pacing

def parse_window(text):
    if not text:
        return None
    m = re.match(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$", text.strip())
    if not m:
        raise SystemExit("--window must look like 09:00-17:00")
    start = timedelta(hours=int(m.group(1)), minutes=int(m.group(2)))
    end = timedelta(hours=int(m.group(3)), minutes=int(m.group(4)))
    if end <= start:
        raise SystemExit("--window end must be after start (overnight windows are unsupported)")
    return start, end


def in_window(now, window):
    if not window:
        return True
    start, end = window
    t = timedelta(hours=now.hour, minutes=now.minute)
    return start <= t < end


def next_window_start(now, window):
    start, _ = window
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0) + start


def build_plan(contacts, now, interval_min, interval_max, limit, daily_left, window, rng=None):
    """Assign each contact a wall-clock slot. Pure function: no sleeps, no IO."""
    rng = rng or random.Random(0)
    plan, cursor = [], now
    for c in contacts:
        if len(plan) >= limit or len(plan) >= daily_left:
            break
        if not in_window(cursor, window):
            cursor = next_window_start(cursor, window)
        plan.append({**c, "planned_at": cursor.isoformat(timespec="seconds")})
        cursor += timedelta(seconds=rng.randint(interval_min, interval_max))
    return plan


# ------------------------------------------------------------------- delivery

def _gmail():
    """Imported lazily: --dry-run must work with no Google libraries installed."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import outreach_mail  # noqa: WPS433 (deliberate, keeps dry-run dependency-free)

    return outreach_mail.get_gmail_service()


def build_message(sender_name, sender_email, to_addr, subject, body, msg_id=None, reply_to=None):
    msg = EmailMessage()
    msg["To"] = to_addr
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["From"] = formataddr((sender_name, sender_email)) if sender_email else sender_name
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id or make_msgid(domain=(sender_email.split("@")[-1] if sender_email else None))
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(body)
    return msg


def deliver(service, contact, subject, body, sender_name, sender_email, mode, reply_to=None):
    """Return (status, draft_id, error). mode: 'drafts' or 'send'."""
    raw = base64.urlsafe_b64encode(
        build_message(sender_name, sender_email, contact["email"], subject, body,
                      reply_to=reply_to).as_bytes()
    ).decode()
    try:
        draft = service.users().drafts().create(
            userId="me", body={"message": {"raw": raw}}
        ).execute()
        draft_id = draft.get("id", "")
        if mode == "drafts":
            return "drafted", draft_id, None
        service.users().drafts().send(userId="me", body={"id": draft_id}).execute()
        return "sent", draft_id, None
    except Exception as exc:  # a single bad address must not kill the campaign
        return "failed", None, f"{type(exc).__name__}: {exc}"[:300]


# ------------------------------------------------------------------------ cli

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Interval bulk outreach: plan, draft, or send a template to a contact list.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples")[-1],
    )
    ap.add_argument("--contacts", required=True, help="file or directory of .md/.csv/.json contacts")
    ap.add_argument("--template", required=True, help="markdown template with 'subject:' frontmatter")
    ap.add_argument("--campaign", required=True, help="campaign slug; the ledger key")
    ap.add_argument("--var", action="append", default=[], metavar="K=V",
                    help="extra merge field (repeatable), e.g. --var package_price=$1,500")
    ap.add_argument("--from-name", default=os.environ.get("OUTREACH_FROM_NAME", ""))
    ap.add_argument("--from-email", default=os.environ.get("OUTREACH_FROM_EMAIL", ""))
    ap.add_argument("--reply-to", default=os.environ.get("OUTREACH_REPLY_TO", ""))
    ap.add_argument("--interval-min", type=int, default=int(os.environ.get("BULK_INTERVAL_MIN", 45)),
                    help="seconds between messages (min)")
    ap.add_argument("--interval-max", type=int, default=int(os.environ.get("BULK_INTERVAL_MAX", 90)),
                    help="seconds between messages (max)")
    ap.add_argument("--daily-cap", type=int, default=int(os.environ.get("BULK_DAILY_CAP", 40)),
                    help="max messages per campaign per day")
    ap.add_argument("--window", default=os.environ.get("BULK_WINDOW", ""),
                    help="send window, e.g. 09:00-17:00 (local time)")
    ap.add_argument("--limit", type=int, default=0, help="cap this pass (0 = no cap)")
    ap.add_argument("--suppress", action="append", default=[], metavar="FILE",
                    help="file of addresses or @domains to skip (repeatable)")
    ap.add_argument("--db", default=DEFAULT_DB, help=f"ledger path (default {DEFAULT_DB})")
    ap.add_argument("--mode", choices=["dry-run", "drafts", "send"], default="drafts")
    ap.add_argument("--dry-run", dest="mode", action="store_const", const="dry-run",
                    help="alias for --mode dry-run")
    ap.add_argument("--yes-send", action="store_true", help="required with --mode send")
    ap.add_argument("--seed", type=int, default=None, help="fix the pacing RNG (reproducible plans)")
    ap.add_argument("--no-sleep", action="store_true", help="ignore pacing delays (test only)")
    args = ap.parse_args(argv)

    if args.interval_min < 5:
        raise SystemExit("--interval-min must be >= 5 seconds (this is a human-paced sender)")
    if args.interval_max < args.interval_min:
        raise SystemExit("--interval-max must be >= --interval-min")
    if args.mode == "send" and not args.yes_send:
        raise SystemExit("--mode send also needs --yes-send; drafts are the default")
    if args.mode == "send" and not args.limit:
        raise SystemExit("--mode send needs --limit so one pass cannot mail the whole list")

    window = parse_window(args.window)
    conn = init_ledger(args.db)
    conn.execute(
        "INSERT OR IGNORE INTO campaigns (slug, template, created_at) VALUES (?,?,?)",
        (args.campaign, os.path.basename(args.template), datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()

    subject_tpl, body_tpl = load_template(args.template)
    contacts, problems = load_contacts(args.contacts)
    suppressed = load_suppressions(conn, args.suppress)

    done = {r[0] for r in conn.execute(
        "SELECT email FROM sends WHERE campaign=? AND status IN ('drafted','sent')", (args.campaign,))}
    today = datetime.now().date().isoformat()
    sent_today = conn.execute(
        "SELECT COUNT(*) FROM sends WHERE campaign=? AND status IN ('drafted','sent')"
        " AND substr(COALESCE(acted_at,''),1,10)=?", (args.campaign, today)
    ).fetchone()[0]

    extra = {}
    for kv in args.var:
        if "=" not in kv:
            raise SystemExit(f"--var needs K=V, got {kv!r}")
        k, v = kv.split("=", 1)
        extra[k.strip()] = v

    pending, skipped = [], []
    for c in contacts:
        if c["email"] in done:
            skipped.append({"email": c["email"], "reason": "already drafted or sent in this campaign"})
            continue
        if is_suppressed(c["email"], suppressed):
            skipped.append({"email": c["email"], "reason": "suppressed"})
            continue
        ctx = {**extra, **c, "email": c["email"], "unsubscribe_line": extra.get(
            "unsubscribe_line",
            "If this isn't for you, reply STOP and we won't write again.")}
        subj, miss_s = render(subject_tpl, ctx)
        body, miss_b = render(body_tpl, ctx)
        if miss_s or miss_b:
            skipped.append({"email": c["email"], "reason": "missing fields: " + ", ".join(miss_s + miss_b)})
            continue
        pending.append({**c, "subject": subj, "body": body})

    daily_left = max(0, args.daily_cap - sent_today)
    limit = args.limit if args.limit else len(pending)
    if not in_window(datetime.now(), window) and args.mode != "dry-run":
        print(json.dumps({
            "status": "outside_window", "window": args.window,
            "pending": len(pending), "skipped": len(skipped),
            "resumes_at": next_window_start(datetime.now(), window).isoformat(timespec="seconds"),
        }, indent=2))
        return 0

    plan = build_plan(pending, datetime.now(), args.interval_min, args.interval_max, limit,
                      daily_left, window, random.Random(args.seed))

    report = {
        "campaign": args.campaign, "mode": args.mode, "db": args.db,
        "contacts": len(contacts), "pending": len(pending), "planned": len(plan),
        "skipped": skipped, "problems": problems,
        "daily_cap": args.daily_cap, "daily_used": sent_today, "daily_left": daily_left,
        "interval": [args.interval_min, args.interval_max], "window": args.window or None,
        "messages": [],
    }

    if not plan:
        report["status"] = "nothing_to_do"
        print(json.dumps(report, indent=2))
        return 0

    if args.mode == "dry-run":
        report["status"] = "planned"
        report["messages"] = [
            {"email": m["email"], "company": m.get("company", ""), "subject": m["subject"],
             "planned_at": m["planned_at"]}
            for m in plan
        ]
        print(json.dumps(report, indent=2))
        return 0

    service = _gmail()
    for i, m in enumerate(plan):
        if not args.no_sleep:
            due = datetime.fromisoformat(m["planned_at"])
            wait = (due - datetime.now()).total_seconds()
            if wait > 0:
                time.sleep(min(wait, 900))
        status, draft_id, err = deliver(service, m, m["subject"], m["body"],
                                        args.from_name, args.from_email, args.mode,
                                        reply_to=args.reply_to)
        conn.execute(
            "INSERT INTO sends (campaign,email,name,company,subject,status,draft_id,error,planned_at,acted_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(campaign,email) DO UPDATE SET status=excluded.status,"
            " draft_id=excluded.draft_id, error=excluded.error, acted_at=excluded.acted_at",
            (args.campaign, m["email"], m.get("name", ""), m.get("company", ""), m["subject"],
             status, draft_id, err, m["planned_at"], datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        report["messages"].append({"email": m["email"], "status": status, "error": err,
                                   "planned_at": m["planned_at"]})
        print(json.dumps({"sent": i + 1, "of": len(plan), "email": m["email"], "status": status}),
              file=sys.stderr)

    report["status"] = "done"
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
