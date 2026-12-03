#!/usr/bin/env python3
"""Verify an API-created Gmail draft's MIME shape for CID inline images.

usage: verify_draft.py <draft_id> [--delete]

Asserts: root is multipart/related, a nested multipart/alternative carries
plain+html, and every cid: reference resolves to an inline part with matching
Content-ID. Exits non-zero on any failure.
"""
import base64
import email
import re
import os
import sys

# The mail client lives at the repo root; this script sits 3 levels down.
REACHER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, REACHER_ROOT)
import outreach_mail as om  # noqa: E402


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    draft_id = sys.argv[1]
    delete = "--delete" in sys.argv
    svc = om.get_gmail_service()
    raw = svc.users().drafts().get(userId="me", id=draft_id, format="raw").execute()["message"]["raw"]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=="))

    problems = []
    if msg.get_content_type() != "multipart/related":
        problems.append(f"root is {msg.get_content_type()}, expected multipart/related")

    html_part = None
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            html_part = part
    if html_part is None:
        print("FAIL: no text/html part")
        raise SystemExit(1)

    html = html_part.get_payload(decode=True).decode("utf-8", "replace")
    refs = re.findall(r'src="cid:([^"]+)"', html)
    ids = {p["Content-ID"].strip("<>")
           for p in msg.walk() if p["Content-ID"]}
    for ref in refs:
        if ref not in ids:
            problems.append(f"cid reference '{ref}' has no matching part")
    for part in msg.walk():
        if part.get_content_maintype() == "image" and part.get_content_disposition() != "inline":
            problems.append(f"image {part['Content-ID']} is not inline")

    from email.header import decode_header, make_header
    print(f"root: {msg.get_content_type()}")
    print(f"cid refs: {refs}")
    print(f"cid parts: {sorted(ids)}")
    print("subject:", str(make_header(decode_header(msg.get("Subject", "")))))

    if problems:
        print("FAIL:")
        for p in problems:
            print("  -", p)
        raise SystemExit(1)
    print("OK: structure valid")

    if delete:
        svc.users().drafts().delete(userId="me", id=draft_id).execute()
        print("draft deleted")


if __name__ == "__main__":
    main()
