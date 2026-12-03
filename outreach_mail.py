#!/usr/bin/env python3
"""REACHER — Gmail triage + drafting CLI.

Subcommands: auth, poll, scan, threads, dispatch, lookup, template, draft, send.
Every path is configurable (see .env.example); nothing is tied to one mailbox
or one machine. Drafting and sending are separate commands on purpose: an agent
may create a draft, only an explicit `send` puts mail on the wire.
"""
import argparse
import base64
import mimetypes
import html as html_lib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from discord_threads import (
    CATEGORY_COLORS,
    Discord,
    approval_components,
    parse_decision,
    triage_embed,
)

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

# Everything below resolves from the environment first, then from the checkout.
# REACHER_HOME is the directory holding this file; STATE_DIR holds the ledger.
BASE_DIR = os.environ.get("REACHER_HOME") or os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.environ.get("REACHER_STATE_DIR") or os.path.join(BASE_DIR, "state")
DB_PATH = os.environ.get("REACHER_DB") or os.path.join(STATE_DIR, "triage_ledger.db")
# Swapping sending identity = swapping these two files (or pointing the env vars at new ones).
# Nothing else in the pipeline is tied to a specific mailbox.
CREDS_PATH = os.environ.get("OUTREACH_GMAIL_CREDENTIALS") or os.path.join(BASE_DIR, "credentials.json")
TOKEN_PATH = os.environ.get("OUTREACH_GMAIL_TOKEN") or os.path.join(BASE_DIR, "token.json")
ENV_PATH = os.environ.get("REACHER_ENV_FILE") or os.path.join(BASE_DIR, ".env")
VAULT_DIR = os.environ.get("REACHER_VAULT_DIR") or os.path.join(BASE_DIR, "vault")


def load_env():
    env = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def get_gmail_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(CREDS_PATH, SCOPES)
            creds = flow.run_local_server(port=0, open_browser=False)
        with open(TOKEN_PATH, "w") as token_file:
            token_file.write(creds.to_json())
        os.chmod(TOKEN_PATH, 0o600)
    return build("gmail", "v1", credentials=creds)


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS emails (
            short_id TEXT PRIMARY KEY,
            thread_id TEXT UNIQUE,
            message_id TEXT,
            sender TEXT,
            subject TEXT,
            category TEXT,
            summary TEXT,
            key_ask TEXT,
            discord_thread_id TEXT,
            gmail_draft_id TEXT,
            draft_body TEXT,
            status TEXT DEFAULT 'NEW'
        )
    """)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(emails)").fetchall()]
    for col in ("summary", "key_ask", "discord_thread_id", "thread_reminded_at", "thread_opened_at"):
        if col not in cols:
            conn.execute(f"ALTER TABLE emails ADD COLUMN {col} TEXT")
    conn.commit()
    return conn


def slugify(text):
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-")[:45]


def vault_sync_enabled():
    """Vault notes are off by default: while the mailbox is a test rig, test tickets must not
    pollute the real Obsidian vault. Turn on with OUTREACH_VAULT_SYNC=1 (or --vault-sync)."""
    return os.environ.get("OUTREACH_VAULT_SYNC", "0").lower() in ("1", "true", "yes", "on")


def sync_obsidian_note(sid, sender, subject, category, status, summary="", key_ask="", draft_body=""):
    if not vault_sync_enabled():
        return
    if not os.path.exists(VAULT_DIR):
        return
    log_dir = os.path.join(VAULT_DIR, "Log")
    os.makedirs(log_dir, exist_ok=True)
    date_prefix = datetime.now().strftime("%Y-%m-%d")

    existing = [f for f in os.listdir(log_dir) if f"_{sid}_" in f and f.endswith(".md")]
    filename = existing[0] if existing else f"{date_prefix}_{sid}_{slugify(subject)}.md"
    filepath = os.path.join(log_dir, filename)

    safe_subj = (subject or "").replace('"', "'")
    safe_sender = (sender or "").replace('"', "'")
    cat_label = category or "Uncategorized"
    fence = "`" * 3

    lines = [
        "---",
        f'ticket_id: "{sid}"',
        f"date: {date_prefix}",
        f"category: {cat_label}",
        f"status: {status}",
        f'sender: "{safe_sender}"',
        f'subject: "{safe_subj}"',
        f"tags: [outreach, {cat_label.lower()}]",
        "---",
        "",
        f"# [{cat_label}] {subject}",
        "",
        f"- **Ticket ID:** `{sid}`",
        f"- **From:** {sender}",
        f"- **Status:** `{status}`",
        "",
        "## Executive Summary",
        summary or "_Pending summary_",
        "",
        "## Key Ask / Action Items",
        key_ask or "_None logged_",
        "",
        "## Gmail Draft / Sent Reply",
        f"{fence}text",
        draft_body or "(No draft generated yet)",
        fence,
        "",
    ]
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def ensure_notif_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            thread_key TEXT PRIMARY KEY,
            thread_id TEXT,
            short_id TEXT,
            first_seen TEXT,
            last_reminded TEXT
        )
    """)
    conn.commit()


def get_or_create_label(service, label_name):
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in labels:
        if lbl["name"].lower() == label_name.lower():
            return lbl["id"]
    created = service.users().labels().create(
        userId="me",
        body={"name": label_name, "labelListVisibility": "labelShow", "messageListVisibility": "show"}
    ).execute()
    return created["id"]


def extract_body(payload):
    if "parts" in payload:
        for part in payload["parts"]:
            if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
                return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="replace")
        for part in payload["parts"]:
            nested = extract_body(part)
            if nested:
                return nested
    elif payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="replace")
    return ""


def cmd_auth(_args):
    service = get_gmail_service()
    profile = service.users().getProfile(userId="me").execute()
    print(json.dumps({"status": "authenticated", "email": profile.get("emailAddress")}))


def cmd_poll(_args):
    conn = init_db()
    service = get_gmail_service()
    res = service.users().threads().list(userId="me", q="is:unread in:inbox", maxResults=10).execute()
    threads = res.get("threads", [])
    new_items = []

    for t in threads:
        tid = t["id"]
        if conn.execute("SELECT 1 FROM emails WHERE thread_id = ?", (tid,)).fetchone():
            continue
        detail = service.users().threads().get(userId="me", id=tid, format="full").execute()
        msg = detail.get("messages", [{}])[-1]
        headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
        short_id = uuid.uuid4().hex[:4].upper()
        sender = headers.get("from", "")
        subject = headers.get("subject", "(No Subject)")
        date_str = headers.get("date", "")
        msg_rfc_id = headers.get("message-id", "")
        body_text = extract_body(msg.get("payload", {}))[:1800] or detail.get("snippet", "")

        conn.execute(
            "INSERT INTO emails (short_id, thread_id, message_id, sender, subject, status) VALUES (?, ?, ?, ?, ?, 'NEW')",
            (short_id, tid, msg_rfc_id, sender, subject)
        )
        conn.commit()
        new_items.append({
            "short_id": short_id,
            "sender": sender,
            "subject": subject,
            "date": date_str,
            "body_preview": body_text
        })
    print(json.dumps(new_items, indent=2))


def cmd_dispatch(args):
    conn = init_db()
    sid = args.short_id.upper()
    row = conn.execute("SELECT thread_id, sender, subject FROM emails WHERE short_id = ?", (sid,)).fetchone()
    if not row:
        raise SystemExit(f"Unknown short_id: {sid}")
    tid, sender, subject = row

    if args.category.lower() == "ignore":
        conn.execute("UPDATE emails SET category='Ignore', status='IGNORED' WHERE short_id=?", (sid,))
        conn.commit()
        print(json.dumps({"status": "ignored", "short_id": sid}))
        return

    service = get_gmail_service()
    label_id = get_or_create_label(service, args.category)
    service.users().threads().modify(userId="me", id=tid, body={"addLabelIds": [label_id]}).execute()

    env = load_env()
    channel_id = (
        env.get("DISCORD_OUTREACH_CHANNEL_ID")
        or env.get("DISCORD_HOME_CHANNEL")
        or os.environ.get("DISCORD_OUTREACH_CHANNEL_ID")
    )
    if not channel_id:
        raise SystemExit("No Discord channel: set DISCORD_OUTREACH_CHANNEL_ID in the env file")

    # Embed, thread and approval buttons live in discord_threads.py so the card
    # layout is testable and the same three buttons are reused everywhere.
    card = Discord(env.get("DISCORD_BOT_TOKEN") or os.environ.get("DISCORD_BOT_TOKEN")).post_triage_card(
        channel_id=channel_id,
        category=args.category,
        subject=subject,
        sender=sender,
        short_id=sid,
        summary=args.summary,
        key_ask=args.key_ask,
    )
    discord_thread_id = card["thread_id"]

    conn.execute(
        "UPDATE emails SET category=?, summary=?, key_ask=?, discord_thread_id=?, status='AWAITING_DECISION' WHERE short_id=?",
        (args.category, args.summary, args.key_ask, discord_thread_id, sid)
    )
    conn.commit()
    sync_obsidian_note(sid, sender, subject, args.category, "AWAITING_DECISION", args.summary, args.key_ask)
    print(json.dumps({
        "status": "dispatched",
        "short_id": sid,
        "discord_thread_id": discord_thread_id,
        "adopted_existing_thread": bool(card.get("adopted")),
    }))



def _parse_template(path):
    """Read a template file: optional --- frontmatter (subject, category) + body with {{fields}}."""
    raw = open(path, encoding="utf-8").read()
    meta, body = {}, raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            body = parts[2].lstrip("\n")
    return meta, body


def _render(text, ctx):
    missing = []

    def sub(m):
        key = m.group(1).strip()
        if key not in ctx or ctx[key] in (None, ""):
            missing.append(key)
            return m.group(0)
        return str(ctx[key])

    out = re.sub(r"\{\{([^}]+)\}\}", sub, text)
    return out, sorted(set(missing))


def cmd_template(args):
    """Render a merge-field template, and optionally drop it into Gmail as a draft (never send).

    With --cid the referenced images are inlined as Content-ID parts, so the mail needs
    no external hosting: multipart/related root, HTML inside a nested alternative, and a
    plain-text fallback for clients that refuse HTML.
    """
    meta, body = _parse_template(args.template)
    asset_dir = args.asset_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vault", "Templates", "assets")

    cid_map, missing_assets = {}, []
    if args.cid:
        for fname in dict.fromkeys(re.findall(r"\{\{asset_base\}\}([^\"'\s>]+)", body)):
            path = os.path.join(asset_dir, os.path.basename(fname))
            if not os.path.exists(path):
                missing_assets.append(fname)
                continue
            stem = re.sub(r"[^A-Za-z0-9_-]", "-", os.path.splitext(os.path.basename(fname))[0])
            cid_map[fname] = (stem, path)
            body = body.replace("{{asset_base}}" + fname, "cid:" + stem)

    ctx = {
        "company": args.company, "contact_first": args.contact_first,
        "from_name": args.from_name, "from_role": args.from_role,
        "from_phone": args.from_phone, "package_price": args.package_price,
        "primer_link": args.primer_link, "personal_line": args.personal_line,
        "cta_label": args.cta_label, "optout_line": args.optout_line,
        "org_address": args.org_address, "asset_base": getattr(args, "asset_base", ""),
    }
    ctx = {k: v for k, v in ctx.items() if v not in (None, "")}
    subject, miss_sub = _render(meta.get("subject", "(no subject)"), ctx)
    rendered, miss_body = _render(body, ctx)
    missing = sorted(set(miss_sub) | set(miss_body))
    result = {
        "template": os.path.basename(args.template),
        "to": args.to,
        "subject": subject,
        "body": rendered,
        "missing_fields": missing,
        "draft_id": None,
    }
    if missing or missing_assets:
        result["status"] = "incomplete"
        if missing_assets:
            result["missing_assets"] = missing_assets
        print(json.dumps(result, indent=2))
        return
    if not args.create_draft:
        result["status"] = "preview"
        if cid_map:
            result["cid_parts"] = [{"content_id": "<%s>" % v[0], "file": os.path.basename(v[1])}
                                   for v in cid_map.values()]
        print(json.dumps(result, indent=2))
        return

    # --- body part, optionally carrying inline CID images ---
    if args.cid:
        plain = re.sub(r"<br\s*/?>", "\n", rendered)
        plain = re.sub(r"</p>|</div>|</tr>", "\n", plain)
        plain = re.sub(r"<[^>]+>", "", plain)
        plain = re.sub(r"\n{3,}", "\n\n", plain)
        plain = html_lib.unescape(plain).strip()

        inner = MIMEMultipart("related")
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText(plain, "plain", "utf-8"))
        alt.attach(MIMEText(rendered, "html", "utf-8"))
        inner.attach(alt)
        for fname, (stem, path) in cid_map.items():
            with open(path, "rb") as fh:
                subtype = os.path.splitext(path)[1].lstrip(".").lower().replace("jpg", "jpeg")
                img = MIMEImage(fh.read(), _subtype=subtype)
            img.add_header("Content-ID", "<%s>" % stem)
            img.add_header("Content-Disposition", "inline", filename=os.path.basename(path))
            inner.attach(img)
        result["cid_parts"] = [{"content_id": "<%s>" % v[0], "file": os.path.basename(v[1]),
                                "bytes": os.path.getsize(v[1])} for v in cid_map.values()]
    else:
        inner = MIMEText(rendered, "html" if args.html else "plain", "utf-8")

    # --- attachments: multipart/mixed wrapping the body ---
    wanted = [a for a in (args.attach or []) if a]
    missing_attach = [a for a in wanted if not os.path.exists(a)]
    if missing_attach:
        result.update({"status": "incomplete", "missing_attachments": missing_attach})
        print(json.dumps(result, indent=2))
        return
    if wanted:
        msg = MIMEMultipart("mixed")
        msg.attach(inner)
        for path in wanted:
            ctype, _ = mimetypes.guess_type(path)
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            with open(path, "rb") as fh:
                part = MIMEBase(maintype, subtype)
                part.set_payload(fh.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=os.path.basename(path))
            msg.attach(part)
        result["attachments"] = [{"file": os.path.basename(p), "bytes": os.path.getsize(p)}
                                 for p in wanted]
    else:
        msg = inner
    msg["To"] = args.to
    msg["Subject"] = subject
    msg["From"] = args.from_name or ""

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    service = get_gmail_service()
    draft = service.users().drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
    result.update({"status": "draft_created", "draft_id": draft.get("id", "")})
    print(json.dumps(result, indent=2))


def cmd_lookup(args):
    conn = init_db()
    if args.discord_thread_id:
        row = conn.execute(
            "SELECT short_id, sender, subject, category, status, draft_body FROM emails WHERE discord_thread_id = ?",
            (args.discord_thread_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT short_id, sender, subject, category, status, draft_body FROM emails WHERE short_id = ?",
            (args.short_id.upper(),)
        ).fetchone()
    if not row:
        print(json.dumps({"error": "Not found"}))
        return
    print(json.dumps({
        "short_id": row[0],
        "sender": row[1],
        "subject": row[2],
        "category": row[3],
        "status": row[4],
        "draft_body": row[5]
    }, indent=2))


def cmd_draft(args):
    conn = init_db()
    sid = args.short_id.upper()
    row = conn.execute(
        "SELECT thread_id, message_id, sender, subject, category, summary, key_ask, gmail_draft_id, discord_thread_id FROM emails WHERE short_id = ?",
        (sid,)
    ).fetchone()
    if not row:
        raise SystemExit(f"Unknown short_id: {sid}")
    tid, rfc_msg_id, sender, subject, category, summary, key_ask, existing_draft_id, discord_thread_id = row

    service = get_gmail_service()
    reply_subj = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    mime_msg = MIMEText(args.body)
    mime_msg["To"] = sender
    mime_msg["Subject"] = reply_subj
    if rfc_msg_id:
        mime_msg["In-Reply-To"] = rfc_msg_id
        mime_msg["References"] = rfc_msg_id

    raw_encoded = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("utf-8")
    draft_payload = {"message": {"raw": raw_encoded, "threadId": tid}}

    if existing_draft_id:
        draft = service.users().drafts().update(userId="me", id=existing_draft_id, body=draft_payload).execute()
    else:
        draft = service.users().drafts().create(userId="me", body=draft_payload).execute()

    draft_id = draft.get("id", "")
    conn.execute(
        "UPDATE emails SET gmail_draft_id=?, draft_body=?, status='DRAFT_READY' WHERE short_id=?",
        (draft_id, args.body, sid)
    )
    conn.commit()
    sync_obsidian_note(sid, sender, subject, category, "DRAFT_READY", summary, key_ask, args.body)
    print(json.dumps({"status": "draft_ready", "short_id": sid, "draft_id": draft_id, "discord_thread_id": discord_thread_id}))


def cmd_send(args):
    conn = init_db()
    sid = args.short_id.upper()
    row = conn.execute(
        "SELECT gmail_draft_id, thread_id, status, sender, subject, category, summary, key_ask, draft_body FROM emails WHERE short_id = ?",
        (sid,)
    ).fetchone()
    if not row or row[2] != "DRAFT_READY":
        raise SystemExit(f"Draft {sid} is not in DRAFT_READY state.")
    draft_id, tid, _, sender, subject, category, summary, key_ask, draft_body = row

    service = get_gmail_service()
    service.users().drafts().send(userId="me", body={"id": draft_id}).execute()
    service.users().threads().modify(userId="me", id=tid, body={"removeLabelIds": ["UNREAD"]}).execute()

    conn.execute("UPDATE emails SET status='SENT' WHERE short_id=?", (sid,))
    conn.commit()
    sync_obsidian_note(sid, sender, subject, category, "SENT", summary, key_ask, draft_body)
    print(json.dumps({"status": "sent", "short_id": sid}))



def cmd_scan(args):
    """Report inbound messages we have not yet reported, plus ones still unanswered."""
    from datetime import datetime, timezone

    conn = init_db()
    ensure_notif_table(conn)
    service = get_gmail_service()
    me = service.users().getProfile(userId="me").execute().get("emailAddress", "").lower()

    res = service.users().threads().list(
        userId="me", q="in:inbox", maxResults=args.limit
    ).execute()
    now = datetime.now(timezone.utc)
    new_items, pending_items = [], []

    for t in res.get("threads", []):
        tid = t["id"]
        detail = service.users().threads().get(userId="me", id=tid, format="full").execute()
        msgs = detail.get("messages", [])
        if not msgs:
            continue
        last = msgs[-1]
        headers = {h["name"].lower(): h["value"] for h in last.get("payload", {}).get("headers", [])}
        sender = headers.get("from", "")
        if me and me in sender.lower():
            continue  # last word in the thread is ours: nothing to answer
        subject = headers.get("subject", "(No Subject)")
        key = f"{tid}:{last['id']}"
        internal = int(last.get("internalDate", 0)) / 1000
        age_hours = round((now.timestamp() - internal) / 3600, 1) if internal else None

        row = conn.execute(
            "SELECT short_id, status FROM emails WHERE thread_id = ?", (tid,)
        ).fetchone()
        if row:
            short_id, status = row
        else:
            short_id = uuid.uuid4().hex[:4].upper()
            conn.execute(
                "INSERT INTO emails (short_id, thread_id, message_id, sender, subject, status)"
                " VALUES (?, ?, ?, ?, ?, 'NEW')",
                (short_id, tid, headers.get("message-id", ""), sender, subject)
            )
            conn.commit()
            status = "NEW"

        seen = conn.execute(
            "SELECT first_seen, last_reminded FROM notifications WHERE thread_key = ?", (key,)
        ).fetchone()
        if status in ("IGNORED", "SENT"):
            continue  # already triaged as noise, or a reply has gone out

        unread = "UNREAD" in last.get("labelIds", [])
        body_text = extract_body(last.get("payload", {}))[:1200] or detail.get("snippet", "")
        item = {
            "short_id": short_id,
            "thread_id": tid,
            "sender": sender,
            "subject": subject,
            "age_hours": age_hours,
            "unread": unread,
            "ledger_status": status,
            "body_preview": body_text,
        }

        if not seen:
            conn.execute(
                "INSERT INTO notifications (thread_key, thread_id, short_id, first_seen) VALUES (?, ?, ?, ?)",
                (key, tid, short_id, now.isoformat())
            )
            conn.commit()
            if status == "NEW":
                item["kind"] = "new"
                new_items.append(item)
            elif age_hours is None or age_hours >= args.min_age_hours:
                item["kind"] = "unanswered"
                pending_items.append(item)
        else:
            first_seen, last_reminded = seen
            due = True
            if last_reminded:
                last_dt = datetime.fromisoformat(last_reminded)
                due = (now - last_dt).total_seconds() >= args.reminder_hours * 3600
            still_open = status in ("NEW", "AWAITING_DECISION", "DRAFT_READY")
            if due and still_open and (age_hours is None or age_hours >= args.min_age_hours):
                conn.execute(
                    "UPDATE notifications SET last_reminded = ? WHERE thread_key = ?",
                    (now.isoformat(), key)
                )
                conn.commit()
                item["kind"] = "unanswered"
                item["first_seen"] = first_seen
                pending_items.append(item)

    new_items.sort(key=lambda x: -(x["age_hours"] or 0))   # newest first
    pending_items.sort(key=lambda x: -(x["age_hours"] or 0))  # most neglected first
    unread_res = service.users().threads().list(
        userId="me", q="is:unread in:inbox", maxResults=100
    ).execute()
    unread_count = len(unread_res.get("threads", []))

    open_rows = conn.execute(
        "SELECT short_id, subject, status FROM emails"
        " WHERE status IN ('AWAITING_DECISION','DRAFT_READY') ORDER BY rowid"
    ).fetchall()
    print(json.dumps({
        "new": new_items[:args.max_new],
        "unanswered": pending_items[:args.max_pending],
        "open_threads": [{"short_id": r[0], "subject": r[1], "status": r[2]} for r in open_rows],
        "inbox_unread": unread_count,
        "counts": {"new": len(new_items), "unanswered": len(pending_items),
                   "open_threads": len(open_rows), "unread": unread_count},
    }, indent=2))



def _discord_ctx():
    env = load_env()
    headers = {"Authorization": f"Bot {env.get('DISCORD_BOT_TOKEN')}", "Content-Type": "application/json"}
    channel = env.get("DISCORD_OUTREACH_CHANNEL_ID") or env.get("DISCORD_HOME_CHANNEL")
    return headers, channel


def _last_inbound_age_hours(service, gid):
    detail = service.users().threads().get(userId="me", id=gid, format="metadata",
                                          metadataHeaders=["From"]).execute()
    msgs = detail.get("messages", [])
    if not msgs:
        return None
    last = msgs[-1]
    internal = int(last.get("internalDate", 0)) / 1000
    if not internal:
        return None
    return round((datetime.now().timestamp() - internal) / 3600, 1)


def _last_from_me(service, gid, me):
    detail = service.users().threads().get(userId="me", id=gid, format="metadata",
                                          metadataHeaders=["From"]).execute()
    msgs = detail.get("messages", [])
    if not msgs:
        return False
    h = {x["name"].lower(): x["value"] for x in msgs[-1].get("payload", {}).get("headers", [])}
    return bool(me) and me in h.get("from", "").lower()


def _find_thread_id(headers, parent_channel, sid):
    """Adopt an existing thread for this short_id instead of ever opening a second one."""
    ch = requests.get(f"https://discord.com/api/v10/channels/{parent_channel}", headers=headers)
    gid = ch.json().get("guild_id") if ch.ok else None
    pools = []
    if gid:
        act = requests.get(f"https://discord.com/api/v10/guilds/{gid}/threads/active", headers=headers)
        if act.ok:
            pools.append(act.json().get("threads", []))
    for q in ("archived/public",):
        arc = requests.get(f"https://discord.com/api/v10/channels/{parent_channel}/threads/{q}", headers=headers)
        if arc.ok:
            pools.append(arc.json().get("threads", []))
    for pool in pools:
        for t in pool:
            if t.get("parent_id") != parent_channel:
                continue
            if sid in (t.get("name") or ""):
                return t["id"]
    return None


def cmd_threads(args):
    """Keep one Discord thread per unanswered email; delete it once a reply has gone out."""
    conn = init_db()
    headers, channel = _discord_ctx()
    service = get_gmail_service()
    me = service.users().getProfile(userId="me").execute().get("emailAddress", "").lower()

    opened, reminded, closed, skipped, errors = [], [], [], [], []
    rows = conn.execute(
        "SELECT short_id, thread_id, sender, subject, category, status, discord_thread_id, thread_reminded_at"
        " FROM emails WHERE status IN ('NEW','AWAITING_DECISION','DRAFT_READY','SENT')"
    ).fetchall()

    for sid, gid, sender, subject, category, status, dtid, reminded_at in rows:
        try:
            replied = status == "SENT" or _last_from_me(service, gid, me)
        except Exception as exc:                      # Gmail hiccup: change nothing
            errors.append({"short_id": sid, "error": f"gmail: {exc}"})
            continue

        if replied:
            if dtid:
                resp = requests.delete(f"https://discord.com/api/v10/channels/{dtid}", headers=headers)
                if resp.status_code in (200, 204, 404):
                    closed.append({"short_id": sid, "thread_id": dtid, "subject": subject})
                elif resp.status_code == 403:
                    # No MANAGE_THREADS (or the thread holds someone else's message):
                    # archive + lock so it drops out of the active list, and say so.
                    arch = requests.patch(f"https://discord.com/api/v10/channels/{dtid}", headers=headers,
                                          json={"archived": True, "locked": True})
                    if arch.status_code < 300:
                        closed.append({"short_id": sid, "thread_id": dtid, "subject": subject,
                                       "action": "archived_locked (no permission to delete)"})
                    else:
                        errors.append({"short_id": sid,
                                       "error": f"delete 403 and archive {arch.status_code}: {arch.text[:100]}"})
                        continue
                else:
                    errors.append({"short_id": sid, "error": f"delete {resp.status_code}: {resp.text[:120]}"})
                    continue
            conn.execute("UPDATE emails SET status='SENT', discord_thread_id=NULL WHERE short_id=?", (sid,))
            conn.commit()
            if not dtid:
                skipped.append({"short_id": sid, "reason": "reply already sent, no thread open"})
            continue

        age = _last_inbound_age_hours(service, gid)
        age_txt = f"{age}h" if age is not None else "unknown"

        if status == "NEW":
            # Never triaged yet: the dispatch step owns this email and opens its own thread.
            skipped.append({"short_id": sid, "reason": "untriaged; dispatch will open the thread"})
            continue

        if not dtid:
            if age is not None and age < args.min_age_hours:
                skipped.append({"short_id": sid, "reason": f"{age_txt} old, below threshold"})
                continue
            body = (
                f"⏳ **Unanswered email — `{sid}`**\n"
                f"**From:** {sender[:200]}\n"
                f"**Subject:** {(subject or '(no subject)')[:200]}\n"
                f"**Category:** {category or 'not classified'} · **Waiting:** {age_txt}\n\n"
                f"Reply here with `confirm {sid}`, `reject {sid}`, or `custom {sid}: <instructions>` "
                f"when you want the reply drafted. This thread deletes itself once a reply is sent."
            )
            short_subject = re.sub(r"^\[[^\]]*\]\s*", "", subject or sid)[:60]
            thread_name = f"[{category or 'Unanswered'}] {short_subject or sid} · {sid}"

            existing = _find_thread_id(headers, channel, sid)
            if existing:
                now = datetime.now().isoformat()
                conn.execute("UPDATE emails SET discord_thread_id=?, thread_opened_at=?, thread_reminded_at=? WHERE short_id=?",
                             (existing, now, now, sid))
                conn.commit()
                opened.append({"short_id": sid, "thread_id": existing, "adopted": True, "subject": subject})
                continue
            msg = requests.post(f"https://discord.com/api/v10/channels/{channel}/messages",
                                headers=headers, json={"content": body})
            if msg.status_code >= 300:
                errors.append({"short_id": sid, "error": f"post {msg.status_code}: {msg.text[:120]}"})
                continue
            mid = msg.json()["id"]
            th = requests.post(f"https://discord.com/api/v10/channels/{channel}/messages/{mid}/threads",
                               headers=headers,
                               json={"name": thread_name, "auto_archive_duration": 10080})
            if th.status_code >= 300:
                errors.append({"short_id": sid, "error": f"thread {th.status_code}: {th.text[:120]}"})
                continue
            now = datetime.now().isoformat()
            conn.execute("UPDATE emails SET discord_thread_id=?, thread_opened_at=?, thread_reminded_at=? WHERE short_id=?",
                         (th.json()["id"], now, now, sid))
            conn.commit()
            opened.append({"short_id": sid, "thread_id": th.json()["id"], "subject": subject})
        else:
            due = True
            if reminded_at:
                try:
                    due = (datetime.now() - datetime.fromisoformat(reminded_at)).total_seconds() >= args.reminder_hours * 3600
                except ValueError:
                    due = True
            if not due:
                continue
            note = (f"🔔 **Still unanswered — `{sid}`** · waiting {age_txt}\n"
                    f"`confirm {sid}` / `reject {sid}` / `custom {sid}: <instructions>`")
            resp = requests.post(f"https://discord.com/api/v10/channels/{dtid}/messages",
                                 headers=headers, json={"content": note})
            if resp.status_code == 404:               # thread vanished: reopen cleanly
                conn.execute("UPDATE emails SET discord_thread_id=NULL WHERE short_id=?", (sid,))
                conn.commit()
                errors.append({"short_id": sid, "error": "thread missing, cleared for reopen"})
                continue
            if resp.status_code >= 300:
                errors.append({"short_id": sid, "error": f"remind {resp.status_code}: {resp.text[:120]}"})
                continue
            conn.execute("UPDATE emails SET thread_reminded_at=? WHERE short_id=?", (datetime.now().isoformat(), sid))
            conn.commit()
            reminded.append({"short_id": sid, "thread_id": dtid, "age_hours": age})

    print(json.dumps({"opened": opened, "reminded": reminded, "closed": closed,
                      "skipped": skipped, "errors": errors,
                      "counts": {"opened": len(opened), "reminded": len(reminded),
                                 "closed": len(closed), "errors": len(errors)}}, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    sub.add_parser("poll")
    sc = sub.add_parser("scan")
    sc.add_argument("--limit", type=int, default=40)
    sc.add_argument("--min-age-hours", type=float, default=6.0)
    sc.add_argument("--reminder-hours", type=float, default=24.0)
    sc.add_argument("--max-new", type=int, default=10)
    sc.add_argument("--max-pending", type=int, default=10)

    dp = sub.add_parser("dispatch")
    dp.add_argument("--short-id", required=True)
    dp.add_argument("--category", required=True)
    dp.add_argument("--summary", required=True)
    dp.add_argument("--key-ask", required=True)

    th = sub.add_parser("threads")
    th.add_argument("--min-age-hours", type=float, default=0.0)
    th.add_argument("--reminder-hours", type=float, default=24.0)

    tp = sub.add_parser("template")
    tp.add_argument("--template", required=True)
    tp.add_argument("--to", required=True)
    tp.add_argument("--company", default="")
    tp.add_argument("--contact-first", default="")
    tp.add_argument("--from-name", default=os.environ.get("OUTREACH_FROM_NAME", ""))
    tp.add_argument("--from-role", default=os.environ.get("OUTREACH_FROM_ROLE", ""))
    tp.add_argument("--from-phone", default="")
    tp.add_argument("--package-price", default="")
    tp.add_argument("--primer-link", default="")
    tp.add_argument("--personal-line", default="")
    tp.add_argument("--cta-label", default="See the 2027 packages")
    tp.add_argument("--optout-line", default="If this isn't for you, reply STOP and we won't write again.")
    tp.add_argument("--org-address", default="")
    tp.add_argument("--create-draft", action="store_true")
    tp.add_argument("--html", action="store_true")
    tp.add_argument("--attach", action="append", default=[], help="file to attach (repeatable)")
    tp.add_argument("--cid", action="store_true", help="inline the referenced images as CID parts (no hosting needed)")
    tp.add_argument("--asset-dir", default="")

    lk = sub.add_parser("lookup")
    lk.add_argument("--discord-thread-id", default="")
    lk.add_argument("--short-id", default="")

    dr = sub.add_parser("draft")
    dr.add_argument("--short-id", required=True)
    dr.add_argument("--body", required=True)

    sn = sub.add_parser("send")
    sn.add_argument("--short-id", required=True)

    args = p.parse_args()
    {"auth": cmd_auth, "scan": cmd_scan, "threads": cmd_threads, "poll": cmd_poll, "dispatch": cmd_dispatch, "lookup": cmd_lookup, "template": cmd_template, "draft": cmd_draft, "send": cmd_send}[args.cmd](args)
