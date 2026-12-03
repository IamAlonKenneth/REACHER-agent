-- REACHER triage ledger — SQLite schema.
--
-- The ledger is the idempotency store for the whole pipeline: one row per
-- inbound email thread, keyed by a 4-char short_id that also lives in the
-- Discord thread name. Re-running the scanner must never create a second row
-- or a second Discord thread, so short_id and thread_id are unique.
--
-- Apply with:  sqlite3 state/triage_ledger.db < schema.sql
-- The application also creates these tables on first run (outreach_mail.py,
-- init_db/ensure_notif_table), so this file documents and can bootstrap a
-- database for tests or inspection.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

BEGIN;

-- One row per inbound Gmail thread we have triaged.
CREATE TABLE IF NOT EXISTS emails (
    short_id            TEXT PRIMARY KEY,          -- 4 hex chars, shown in the Discord thread name
    thread_id           TEXT UNIQUE,               -- Gmail thread id
    message_id          TEXT,                      -- RFC 822 Message-ID of the message we answer
    sender              TEXT,
    subject             TEXT,
    category            TEXT,                      -- Sponsor|Partnership|Speaker|Invitations|Venues|Ignore
    summary             TEXT,                      -- what the email asks for, written for a human
    key_ask             TEXT,                      -- the one thing the reply has to settle
    discord_thread_id   TEXT,
    gmail_draft_id      TEXT,
    draft_body          TEXT,
    status              TEXT NOT NULL DEFAULT 'NEW',  -- NEW|AWAITING_DECISION|DRAFT_READY|SENT|IGNORED
    thread_reminded_at  TEXT,                      -- ISO-8601; reminder backoff (max 1 per 24h)
    thread_opened_at    TEXT                       -- ISO-8601; first time we opened the thread
);

-- Scanner filters on status on every pass; lookup by Gmail thread decides
-- whether an inbound message is new.
CREATE INDEX IF NOT EXISTS idx_emails_status      ON emails (status);
CREATE INDEX IF NOT EXISTS idx_emails_thread      ON emails (thread_id);
CREATE INDEX IF NOT EXISTS idx_emails_discord     ON emails (discord_thread_id);

-- Reminder ledger for unanswered threads, keyed by "<gmail_thread>:<last_message>".
-- Keeping the last-message id in the key means a new reply re-arms the reminder.
CREATE TABLE IF NOT EXISTS notifications (
    thread_key      TEXT PRIMARY KEY,
    thread_id       TEXT,
    short_id        TEXT,
    first_seen      TEXT,
    last_reminded   TEXT
);

CREATE INDEX IF NOT EXISTS idx_notifications_short ON notifications (short_id);

COMMIT;
