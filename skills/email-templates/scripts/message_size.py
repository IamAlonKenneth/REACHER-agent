#!/usr/bin/env python3
"""Report the real weight of a Gmail message: MIME size, base64 overhead, image share.

usage: message_size.py <message_id>

Gmail's web client clips messages above ~102 KB. Base64 inflates binary parts by ~33%,
so image bytes count 4/3 against that budget. Run this on a message you actually sent
rather than estimating from the asset sizes on disk.
"""
import base64
import os
import sys

# The mail client lives at the repo root; this script sits 3 levels down.
REACHER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, REACHER_ROOT)
import outreach_mail as om  # noqa: E402

CLIP_LIMIT = 102 * 1024


def kb(n):
    return f"{n / 1024:,.1f} KB"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    mid = sys.argv[1]
    svc = om.get_gmail_service()

    meta = svc.users().messages().get(userId="me", id=mid, format="metadata").execute()
    estimate = meta.get("sizeEstimate", 0)
    print(f"sizeEstimate:  {kb(estimate)}  ({estimate} bytes)")

    raw = svc.users().messages().get(userId="me", id=mid, format="raw").execute()["raw"]
    decoded = base64.urlsafe_b64decode(raw + "==")
    print(f"decoded MIME:  {kb(len(decoded))}")
    print(f"base64 wire:   {kb(len(raw))}")

    full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
    image_bytes = text_bytes = 0

    def walk(part):
        nonlocal image_bytes, text_bytes
        size = (part.get("body") or {}).get("size") or 0
        mime = part.get("mimeType", "")
        if mime.startswith("image/"):
            image_bytes += size
        elif mime.startswith("text/"):
            text_bytes += size
        for child in part.get("parts") or []:
            walk(child)

    walk(full["payload"])
    print(f"images:        {kb(image_bytes)}  -> {kb(image_bytes * 4 // 3)} as base64")
    print(f"text parts:    {kb(text_bytes)}")

    if estimate > CLIP_LIMIT:
        print(f"\nOVER the ~{kb(CLIP_LIMIT)} clip threshold: Gmail web will show 'Message clipped'.")
        print("Shrink the image bands (600 px wide, q72) or drop one of them.")
    else:
        print(f"\nUnder the ~{kb(CLIP_LIMIT)} clip threshold ({estimate / CLIP_LIMIT:.0%} of it).")


if __name__ == "__main__":
    main()
