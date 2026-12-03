---
name: outreach-drafting
description: Handles button clicks and thread replies to generate Gmail drafts and send only when explicitly approved.
---
1. **Identify the Ticket ID (`short_id`):**
   - If triggered by a button (`confirm_<ID>`, `reject_<ID>`, `custom_<ID>`) or message containing an ID, extract `<ID>`.
   - Read typos of the commands as intent (`cinfirm 2057` = `confirm 2057`, `sned` = `send`) and
     proceed with drafting. Asking for confirmation of an obvious typo stalls a draft that is held
     anyway; only ask when the intent is genuinely ambiguous.
   - If replying inside a Discord thread without specifying an ID, run from
     `${REACHER_HOME:-.}`:
     `./outreach_mail.py lookup --discord-thread-id <current_thread_id>`
   - `lookup` returns only `short_id`, `sender`, `subject`, `category`, `status`, `draft_body`. The
     Gmail `thread_id` (needed to read the mail) and the ticket's `summary` / `key_ask` live in the
     ledger, so query it with the profile venv's sqlite3 module (the `sqlite3` CLI may not be on
     PATH):
     ```bash
     cd "${REACHER_HOME:-.}" && python3 -c '
     import sqlite3, json
     c = sqlite3.connect("state/triage_ledger.db"); c.row_factory = sqlite3.Row
     print(json.dumps(dict(c.execute("select * from emails where short_id=?", ("<ID>",)).fetchone()), indent=2))'
     ```

2. **If the user clicked `custom_<ID>` (without instructions yet):**
   - Reply inside the thread: `✏️ What specific points or instructions should I include in the custom reply for <ID>?` and wait for their reply.

3. **When asked to draft (`confirm`, `reject`, or `custom: <instructions>`):**
   - **Read the message first.** The ledger stores no body and the CLI has no `show` command, so
     fetch the thread through the tool's own Gmail client (profile venv, from the profile root):
     ```bash
     cd "${REACHER_HOME:-.}" && python3 - <<'EOF'
     import sys, base64; sys.path.insert(0, "tools"); import outreach_mail as om
     svc = om.get_gmail_service()
     t = svc.users().threads().get(userId="me", id="<thread_id>", format="full").execute()
     # per message: payload["headers"] for From/To/Subject, then recurse payload["parts"] for
     # mimeType text/plain|text/html and base64.urlsafe_b64decode(body["data"])
     EOF
     ```
     Always run the tool with `.venv/bin/python` — system python has none of the Google libraries.
     Drafting off the subject line alone invents event details. `scripts/read_thread.py <thread_id>`
     in this skill prints every message of a thread (From/To/Cc/Date/Subject plus decoded text and
     HTML bodies) in one shot, which is faster than retyping the part walk.
   - Write a concise, warm reply following `MEMORY.md` standards.
   - **A confirmation restates the concrete date and timezone**, never a bare relative "tomorrow":
     `Tomorrow at 3:00 PM works for me, Friday 4 December, Manila time.` Derive the weekday with
     `date -d tomorrow '+%A, %d %B %Y'` instead of reasoning it out. Then say what happens next (call
     link, platform or venue choice) and what the counterpart must prepare, ideally nothing.
   - Write the body to a scratch file and pass it as `--body "$(cat /tmp/body.txt)"`. Long,
     multi-paragraph bodies with apostrophes and curly quotes get mangled by inline shell quoting.
   - Save strictly as a Gmail Draft via:
     `./outreach_mail.py draft --short-id <ID> --body "$(cat /tmp/body.txt)"`
   - **Verify before announcing.** Read the draft back with
     `svc.users().drafts().get(userId="me", id=<draft_id>, format="full")` and confirm To,
     Subject, threadId and body. Quote the verified To line in the preview instead of the address
     you assumed.
   - Post the formatted preview inside the thread:
     **📝 Gmail Draft Saved (`<ID>`) — Held as Draft (Not Sent)**
     ```text
     <Draft Text>
     ```
     *Reply `send` in this thread to send this email, or `edit: <changes>` to revise it.*

4. **When asked to `edit: <changes>`:**
   - Revise the draft, re-run `outreach_mail.py draft --short-id <ID> --body "<Updated Text>"`, and show the updated preview.

5. **When explicitly commanded `send` (or `send <ID>`):**
   - Run `./outreach_mail.py send --short-id <ID>` from `${REACHER_HOME:-.}`.
   - Reply in the thread: `✅ Email sent and Gmail thread marked as read.`

## Money in a reply

- Write amounts in full and in words: `PHP 5,000,000.00 (five million pesos)`. A bare figure such as
  "5M" defaults to PHP — state the assumption in the Discord message so one `edit:` corrects it
  rather than stalling the draft on a currency question.
- Close the reply with a concrete ask that the amount makes actionable: authorized signatory name
  and designation, billing details, logo/brand assets, then the agreement plus deliverables sheet.
- The ledger has no amount column. Add a **Sponsorship Value:** bullet (e.g. `PHP 5,000,000.00`)
  to the ticket note (`<vault>/Log/<date>_<ID>_<slug>.md`) and repeat the figure in the draft body,
  which is what survives the note being regenerated at `draft`/`send` time.

## Pitfalls

- **Vault notes are off by default** while the mailbox is a test rig. `sync_obsidian_note` returns
  early unless `OUTREACH_VAULT_SYNC=1` is set. Never enable it for test tickets, and never treat a
  missing note as a bug to fix. The vault is for real sponsors, not rehearsal.
- `~` does not expand to `/root` inside this profile: commands written as
  `~/.hermes/profiles/outreach/tools/outreach_mail.py` resolve to `home/.hermes/...` and fail with
  "No such file or directory". From the profile root call `./outreach_mail.py`, or spell the
  absolute `${REACHER_HOME}/outreach_mail.py` path.
- `draft` sets `To:` from the ledger's `sender`, i.e. the original message's From. On an outbound
  invite — where the sender is our own address — the draft is addressed back to us. Quote the
  verified To line in the preview and ask for the contact's real address instead of sending a reply
  to ourselves. In a mailbox test loop (our address invites our own personal address, and that
  address replies) the self-addressed To line is correct: save the draft and flag it, do not refuse.
- `send` refuses unless status is `DRAFT_READY`, so a `send` command arriving before any `draft`
  means draft first, then send.
- "Reply with a confirmation" / "draft a reply" is a drafting instruction, never a send trigger.
  Only the literal `send` / `send <ID>` releases the draft.
