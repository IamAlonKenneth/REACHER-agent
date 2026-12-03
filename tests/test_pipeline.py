#!/usr/bin/env python3
"""Offline tests for the REACHER pipeline.

No network, no Google credentials, no Discord token. The delivery paths are
driven by fakes, so these tests prove the branching (draft vs send, resume,
suppression, adoption of an existing thread) rather than the HTTP calls.

Run with the profile venv (system python has no Google libraries):

    ~/.hermes/profiles/outreach/.venv/bin/python -m unittest discover -s tests -v

or simply `python3 -m unittest discover -s tests` where the libs are installed.
"""

import argparse
import contextlib
import importlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bulk_outreach  # noqa: E402
import discord_threads  # noqa: E402

TMP = tempfile.mkdtemp(prefix="reacher-tests-")
DB = os.path.join(TMP, "ledger.db")


# --------------------------------------------------------------------- fakes

class _Drafts:
    def __init__(self, ok=True):
        self.ok = ok
        self.created = []
        self.sent = []

    def create(self, userId, body):
        if not self.ok:
            raise RuntimeError("gmail said no")
        self.created.append(body)
        return _Exec({"id": f"draft-{len(self.created)}"})

    def send(self, userId, body):
        self.sent.append(body["id"])
        return _Exec({"id": "msg-1"})


class _Exec:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class FakeGmail:
    def __init__(self, ok=True):
        self._drafts = _Drafts(ok)

    def users(self):
        return self

    def drafts(self):
        return self._drafts


class FakeDiscord:
    """Captures the card request instead of calling Discord."""
    last = None

    def __init__(self, *a, **kw):
        pass

    def post_triage_card(self, **kw):
        FakeDiscord.last = kw
        return {"thread_id": "thread-123", "message_id": "msg-123", "adopted": False}


# --------------------------------------------------------------------- tests

class TestDiscordPayloads(unittest.TestCase):
    def test_embed_clips_and_colours(self):
        e = discord_threads.triage_embed("Sponsor", "x" * 500, "a@b.c", "1d8e", "sum", "ask")
        self.assertEqual(e["color"], discord_threads.CATEGORY_COLORS["Sponsor"])
        self.assertLessEqual(len(e["title"]), 256)
        self.assertEqual(e["fields"][1]["value"], "`1d8e`")
        unknown = discord_threads.triage_embed("Nope", "s", "a", "1d8e", "s", "a")
        self.assertEqual(unknown["color"], discord_threads.DEFAULT_COLOR)

    def test_three_buttons_with_stable_ids(self):
        row = discord_threads.approval_components("1d8e")
        ids = [c["custom_id"] for c in row[0]["components"]]
        self.assertEqual(ids, ["confirm_1D8E", "reject_1D8E", "custom_1D8E"])

    def test_parse_decision(self):
        p = discord_threads.parse_decision
        self.assertEqual(p("confirm", "1D8E")["decision"], "confirm")
        self.assertEqual(p("reject 1d8e")["short_id"], "1D8E")
        self.assertEqual(p("custom 1D8E: mention the panel date")["instructions"], "mention the panel date")
        self.assertEqual(p("custom: keep it short", "ABCD")["instructions"], "keep it short")
        self.assertIsNone(p("thanks!"))
        self.assertIsNone(p("confirm"))  # no ticket anywhere

    def test_thread_name_capped(self):
        self.assertLessEqual(len(discord_threads.thread_name("Sponsor", "s" * 400)), 95)


class TestSchema(unittest.TestCase):
    def test_schema_applies_and_matches_init_db(self):
        path = os.path.join(TMP, "schema.db")
        conn = sqlite3.connect(path)
        conn.executescript((ROOT / "schema.sql").read_text())
        cols = [r[1] for r in conn.execute("PRAGMA table_info(emails)")]
        self.assertEqual(len(cols), 14)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        conn.close()

        sys.path.insert(0, str(ROOT))
        os.environ["REACHER_STATE_DIR"] = TMP
        os.environ["REACHER_DB"] = path
        import outreach_mail
        importlib.reload(outreach_mail)
        again = outreach_mail.init_db()   # must not raise on an existing schema
        outreach_mail.ensure_notif_table(again)
        self.assertEqual(len([r[1] for r in again.execute("PRAGMA table_info(emails)")]), 14)


class TestContactsAndRendering(unittest.TestCase):
    def test_loads_markdown_dir_and_dedupes(self):
        contacts, problems = bulk_outreach.load_contacts(ROOT / "examples" / "contacts")
        emails = [c["email"] for c in contacts]
        self.assertIn("ada.lovelace@example.com", emails)
        self.assertEqual(len(emails), len(set(emails)), "contacts must be deduped")
        self.assertTrue(any("duplicate" in p for p in problems))

    def test_render_reports_missing_fields(self):
        out, missing = bulk_outreach.render("Hi {{first_name}} at {{company}}", {"first_name": "Ada"})
        self.assertEqual(out, "Hi Ada at {{company}}")
        self.assertEqual(missing, ["company"])


class TestPlan(unittest.TestCase):
    def test_spacing_respects_interval_and_limit(self):
        from datetime import datetime, timedelta
        contacts = [{"email": f"u{i}@example.com"} for i in range(5)]
        now = datetime(2027, 1, 1, 10, 0, 0)
        plan = bulk_outreach.build_plan(contacts, now, 60, 120, 3, 40, None)
        self.assertEqual(len(plan), 3)
        stamps = [datetime.fromisoformat(m["planned_at"]) for m in plan]
        self.assertGreaterEqual((stamps[1] - stamps[0]).total_seconds(), 60)
        self.assertLessEqual((stamps[1] - stamps[0]).total_seconds(), 120)

    def test_daily_cap_wins_over_limit(self):
        from datetime import datetime
        contacts = [{"email": f"u{i}@example.com"} for i in range(10)]
        plan = bulk_outreach.build_plan(contacts, datetime(2027, 1, 1, 10), 30, 30, 10, 2, None)
        self.assertEqual(len(plan), 2)

    def test_window_pushes_to_next_day(self):
        from datetime import datetime
        window = bulk_outreach.parse_window("09:00-17:00")
        plan = bulk_outreach.build_plan([{"email": "a@example.com"}],
                                        datetime(2027, 1, 1, 18, 30), 30, 30, 1, 5, window)
        self.assertEqual(plan[0]["planned_at"], "2027-01-02T09:00:00")

    def test_bad_window_rejected(self):
        with self.assertRaises(SystemExit):
            bulk_outreach.parse_window("17:00-09:00")


def _quiet(mod, argv):
    with contextlib.redirect_stdout(io.StringIO()):
        return mod.main(argv)


class TestBulkDelivery(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(TMP, f"bulk-{self._testMethodName}.db")
        self.gmail = FakeGmail()
        self._orig = bulk_outreach._gmail
        bulk_outreach._gmail = lambda: self.gmail

    def tearDown(self):
        bulk_outreach._gmail = self._orig

    def _argv(self, mode="drafts", extra=()):
        return [
            "--contacts", str(ROOT / "examples" / "contacts"),
            "--template", str(ROOT / "examples" / "templates" / "sponsor-intro.md"),
            "--campaign", "test", "--db", self.db, "--mode", mode,
            "--interval-min", "5", "--interval-max", "6", "--no-sleep", "--seed", "1",
            "--suppress", str(ROOT / "examples" / "suppression.txt"),
            "--var", "from_name=Ada", "--var", "org_name=Org", "--var", "org_website=o.example",
            "--var", "event_name=Conf", "--var", "event_date=1 Jan", "--var", "package_price=10",
            "--var", "from_role=Partnerships", *extra,
        ]

    def test_drafts_then_resume_skips(self):
        self.assertEqual(_quiet(bulk_outreach, self._argv()), 0)
        conn = sqlite3.connect(self.db)
        rows = conn.execute("SELECT email,status FROM sends ORDER BY email").fetchall()
        self.assertEqual([r[1] for r in rows], ["drafted", "drafted", "drafted"])
        self.assertNotIn("bounce.test@example.invalid", [r[0] for r in rows])
        conn.close()

        # second pass: everything already drafted, nothing to do
        self.assertEqual(_quiet(bulk_outreach, self._argv()), 0)
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0], 3)
        conn.close()

    def test_send_requires_confirmation_and_limit(self):
        with self.assertRaises(SystemExit):
            bulk_outreach.main(self._argv(mode="send"))
        with self.assertRaises(SystemExit):
            bulk_outreach.main(self._argv(mode="send", extra=("--yes-send",)))

    def test_send_mode_marks_sent(self):
        self.assertEqual(
            _quiet(bulk_outreach, self._argv(mode="send", extra=("--yes-send", "--limit", "2"))), 0)
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM sends WHERE status='sent'").fetchone()[0], 2)
        conn.close()
        self.assertEqual(len(self.gmail._drafts.sent), 2)

    def test_gmail_failure_recorded_not_fatal(self):
        bulk_outreach._gmail = lambda: FakeGmail(ok=False)
        self.assertEqual(_quiet(bulk_outreach, self._argv()), 0)
        conn = sqlite3.connect(self.db)
        statuses = {r[0] for r in conn.execute("SELECT status FROM sends")}
        self.assertEqual(statuses, {"failed"})
        conn.close()


class TestDispatchUsesSharedCard(unittest.TestCase):
    """The refactor must route cmd_dispatch through discord_threads, not inline JSON."""

    def test_dispatch_writes_thread_and_adopts(self):
        os.environ["REACHER_STATE_DIR"] = TMP
        os.environ["REACHER_DB"] = os.path.join(TMP, "dispatch.db")
        os.environ["REACHER_ENV_FILE"] = "/nonexistent/.env"
        os.environ["DISCORD_OUTREACH_CHANNEL_ID"] = "chan-1"
        import outreach_mail
        importlib.reload(outreach_mail)

        class Svc:
            def users(self):
                return self

            def labels(self):
                return self

            def list(self, userId):
                return _Exec({"labels": []})

            def create(self, userId, body):
                return _Exec({"id": "lbl-1"})

            def threads(self):
                return self

            def modify(self, userId, id, body):
                return _Exec({})

        outreach_mail.get_gmail_service = lambda: Svc()
        outreach_mail.Discord = FakeDiscord
        conn = outreach_mail.init_db()
        conn.execute("INSERT INTO emails (short_id, thread_id, sender, subject, status)"
                     " VALUES ('1D8E','t1','ada@example.com','Hello','NEW')")
        conn.commit()
        conn.close()

        args = argparse.Namespace(short_id="1d8e", category="Sponsor",
                                  summary="wants a pack", key_ask="send prices")
        with contextlib.redirect_stdout(io.StringIO()):
            outreach_mail.cmd_dispatch(args)

        row = sqlite3.connect(os.environ["REACHER_DB"]).execute(
            "SELECT status, discord_thread_id FROM emails WHERE short_id='1D8E'").fetchone()
        self.assertEqual(row, ("AWAITING_DECISION", "thread-123"))
        self.assertEqual(FakeDiscord.last["short_id"], "1D8E")
        self.assertEqual(FakeDiscord.last["channel_id"], "chan-1")
        self.assertEqual(FakeDiscord.last["category"], "Sponsor")


if __name__ == "__main__":
    unittest.main(verbosity=2)
