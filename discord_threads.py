#!/usr/bin/env python3
"""Discord thread + approval handlers for the REACHER triage pipeline.

The triage agent posts one embed per inbound email, opens a thread under it, and
offers three approval buttons. Those three objects are pure payload builders here
so they can be unit-tested without a network or a bot token:

    triage_embed(...)        -> embed dict
    approval_components(...) -> action-row dict
    prompt_text(...)         -> str

`Discord` is the thin REST layer (only the four endpoints this pipeline needs).
`parse_decision()` turns a human reply in the thread into an action, so a person
can type `confirm 1D8E` / `custom 1D8E: mention the panel date` instead of
clicking.
"""

from __future__ import annotations

import os
import re

import requests

API_BASE = os.environ.get("DISCORD_API_BASE", "https://discord.com/api/v10")

# Embed colour per triage category.
CATEGORY_COLORS = {
    "Sponsor": 0xF59E0B,
    "Partnership": 0x3B82F6,
    "Speaker": 0x8B5CF6,
    "Invitations": 0x10B981,
    "Venues": 0xEC4899,
}
DEFAULT_COLOR = 0x64748B

# custom_id -> decision, used by whatever handles the button interaction.
DECISIONS = ("confirm", "reject", "custom")


def triage_embed(category, subject, sender, short_id, summary, key_ask):
    """The card a reviewer sees. Field values are clipped to Discord's limits."""
    return {
        "title": f"[{(category or 'Uncategorised').upper()}] {(subject or '(no subject)')[:200]}",
        "color": CATEGORY_COLORS.get(category, DEFAULT_COLOR),
        "fields": [
            {"name": "👤 Sender", "value": (sender or "unknown")[:256], "inline": True},
            {"name": "🆔 Ticket ID", "value": f"`{short_id}`", "inline": True},
            {"name": "📋 Executive Summary", "value": (summary or "—")[:1024], "inline": False},
            {"name": "🎯 Key Ask / Action Items", "value": (key_ask or "—")[:1024], "inline": False},
        ],
        "footer": {"text": "Use the thread below to review, edit, or approve the Gmail draft."},
    }


def custom_id(decision, short_id):
    """Button custom_id. The handler splits on the last underscore."""
    return f"{decision}_{short_id.upper()}"


def approval_components(short_id):
    """One action row: confirm / reject / custom."""
    return [
        {
            "type": 1,
            "components": [
                {"type": 2, "style": 3, "label": "✅ Draft Confirm", "custom_id": custom_id("confirm", short_id)},
                {"type": 2, "style": 4, "label": "❌ Draft Reject", "custom_id": custom_id("reject", short_id)},
                {"type": 2, "style": 1, "label": "✏️ Custom Reply", "custom_id": custom_id("custom", short_id)},
            ],
        }
    ]


def prompt_text(short_id):
    return (
        f"**How should I draft the reply for `{short_id}`?**\n"
        f"Click a button below *(active for 3 mins)* or reply directly in this thread at any time with:\n"
        f"• `confirm` — Draft an acceptance / next-steps reply\n"
        f"• `reject` — Draft a polite decline\n"
        f"• `custom: <instructions>` — Draft a tailored message"
    )


def thread_name(category, subject):
    """Thread names carry the ticket id only if the caller appends it; Discord caps at 100."""
    return f"[{category or 'Triage'}] {subject or '(no subject)'}"[:95]


_DECISION_RE = re.compile(
    r"^\s*(?P<decision>confirm|reject|custom)\b(?P<rest>.*)$", re.IGNORECASE | re.DOTALL
)
_TICKET_RE = re.compile(r"\b([0-9A-F]{4})\b", re.IGNORECASE)


def parse_decision(text, short_id=None):
    """Parse a human reply (or a button label) into {'decision', 'short_id', 'instructions'}.

    Accepts: `confirm`, `confirm 1D8E`, `custom: mention the panel date`,
    `custom 1D8E: ...`. Returns None when the text is not a decision.
    """
    if not text:
        return None
    m = _DECISION_RE.match(text)
    if not m:
        return None
    decision = m.group("decision").lower()
    rest = m.group("rest") or ""
    ticket = short_id.upper() if short_id else None
    if not ticket:
        hit = _TICKET_RE.search(rest)
        if hit:
            ticket = hit.group(1).upper()
            rest = rest.replace(hit.group(0), "", 1)
    rest = rest.strip().lstrip(":：-—").strip()
    if not ticket:
        return None
    return {"decision": decision, "short_id": ticket, "instructions": rest or None}


class Discord:
    """Minimal Discord REST client: the four calls the pipeline makes."""

    def __init__(self, bot_token=None, base_url=API_BASE, session=None, timeout=20):
        token = bot_token or os.environ.get("DISCORD_BOT_TOKEN")
        if not token:
            raise RuntimeError("no Discord bot token (set DISCORD_BOT_TOKEN)")
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update({"Authorization": f"Bot {token}"})
        self.timeout = timeout

    # -- raw --
    def _req(self, method, path, **kw):
        url = f"{self.base_url}{path}"
        resp = self.session.request(method, url, timeout=self.timeout, **kw)
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    # -- messages / threads --
    def post_message(self, channel_id, content=None, embeds=None, components=None):
        body = {}
        if content:
            body["content"] = content
        if embeds:
            body["embeds"] = embeds
        if components:
            body["components"] = components
        return self._req("POST", f"/channels/{channel_id}/messages", json=body)

    def create_thread(self, channel_id, message_id, name, auto_archive_minutes=1440):
        return self._req(
            "POST",
            f"/channels/{channel_id}/messages/{message_id}/threads",
            json={"name": name, "auto_archive_duration": auto_archive_minutes},
        )

    def close_thread(self, thread_id):
        """Delete, or archive+lock when the bot lacks MANAGE_THREADS (403)."""
        resp = self.session.delete(f"{self.base_url}/channels/{thread_id}", timeout=self.timeout)
        if resp.status_code in (200, 204, 404):
            return {"action": "deleted"}
        if resp.status_code == 403:
            self._req("PATCH", f"/channels/{thread_id}", json={"archived": True, "locked": True})
            return {"action": "archived_locked"}
        resp.raise_for_status()
        return {"action": "unknown"}

    def find_thread(self, parent_channel, short_id):
        """Adopt an existing thread instead of opening a second one."""
        pools = []
        ch = self.session.get(f"{self.base_url}/channels/{parent_channel}", timeout=self.timeout)
        gid = ch.json().get("guild_id") if ch.ok else None
        if gid:
            act = self.session.get(f"{self.base_url}/guilds/{gid}/threads/active", timeout=self.timeout)
            if act.ok:
                pools.append(act.json().get("threads", []))
        arc = self.session.get(
            f"{self.base_url}/channels/{parent_channel}/threads/archived/public", timeout=self.timeout
        )
        if arc.ok:
            pools.append(arc.json().get("threads", []))
        for pool in pools:
            for t in pool:
                if t.get("parent_id") == parent_channel and short_id.upper() in (t.get("name") or "").upper():
                    return t["id"]
        return None

    # -- the composed flow --
    def post_triage_card(self, channel_id, category, subject, sender, short_id, summary, key_ask,
                         auto_archive_minutes=1440):
        """Embed + thread + approval buttons, in the order that fails safely.

        The thread is created before the prompt is posted, so a prompt failure
        never leaves a message with buttons that point nowhere.
        """
        existing = self.find_thread(channel_id, short_id)
        if existing:
            return {"thread_id": existing, "adopted": True}
        msg = self.post_message(
            channel_id, embeds=[triage_embed(category, subject, sender, short_id, summary, key_ask)]
        )
        thread = self.create_thread(channel_id, msg["id"], thread_name(category, subject),
                                    auto_archive_minutes)
        self.post_message(
            thread["id"], content=prompt_text(short_id), components=approval_components(short_id)
        )
        return {"thread_id": thread["id"], "message_id": msg["id"], "adopted": False}
