#!/usr/bin/env python3
"""Dump every message of a Gmail thread: headers plus decoded text/plain and text/html bodies.

Usage (inside the project venv, from anywhere):
    python3 skills/outreach-drafting/scripts/read_thread.py <thread_id>

The thread id comes from state/triage_ledger.db (column `thread_id`), not from `lookup`.
"""
import base64
import os
import sys

# The skill lives at <repo>/skills/outreach-drafting/scripts/, the mail client at <repo>.
REACHER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, REACHER_ROOT)

import outreach_mail as om  # noqa: E402


def bodies(part):
    out = []
    data = part.get("body", {}).get("data")
    if data:
        out.append((part.get("mimeType"), base64.urlsafe_b64decode(data).decode("utf-8", "replace")))
    for child in part.get("parts") or []:
        out.extend(bodies(child))
    return out


def main(thread_id, limit_html=1500):
    svc = om.get_gmail_service()
    thread = svc.users().threads().get(userId="me", id=thread_id, format="full").execute()
    for msg in thread["messages"]:
        headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
        print("=" * 70)
        for key in ("from", "to", "cc", "date", "subject"):
            if headers.get(key):
                print(f"{key.title()}: {headers[key]}")
        print("-" * 70)
        for mime, body in bodies(msg["payload"]):
            print(f"[{mime}]")
            print(body[:limit_html] if mime == "text/html" else body)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: read_thread.py <gmail_thread_id>")
    main(sys.argv[1])
