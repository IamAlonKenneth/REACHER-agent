---
name: email-templates
description: Use when building or sending branded email templates.
version: 1.0.0
author: Hermes (outreach profile)
license: MIT
metadata:
  hermes:
    tags: [email, gmail, templates, cid, deliverability]
    related_skills: [outreach-drafting, sponsorship-outreach-campaigns, email-triage]
---

# Branded email templates

Templates live as vault markdown with `{{merge_fields}}`; the tool renders them, previews
them, or drops them in Gmail as a draft. Nothing sends without an explicit go-ahead.

## When to Use

- User asks to turn artwork, a poster, a screenshot or an existing email into a template.
- A branded or HTML mail is needed for a sponsor/partner campaign.
- Images must appear in an email without hosting them anywhere.
- A template renders wrong — images arrive as attachments, layout collapses, merge fields blank.

Not for drafting replies to inbound mail — that is `outreach-drafting`.

## Delivery rule — read this before choosing a template

**Cold first contact is always plain text. Always recommend it, even when the user asks for
the branded version.** Images, inline or hosted, add payload and read as promotional bulk to
filters — the exact pattern that gets a sponsor pitch binned. The branded HTML/CID version is
for the second touch onward: after they reply, or as the cover when sending the deck.

Say so once, plainly, then build what they asked for.

## Template anatomy

```
---
name: example-summit-2027-branded
kind: branded-html          # or first-touch
use: after a reply, or as the deck cover — not for a cold first touch
category: Sponsor
subject: "{{company}} — Example Summit 2027 partnership"
---
<body: markdown, or full HTML for kind: branded-html>
```

Fields: `{{company}} {{contact_first}} {{personal_line}} {{package_price}} {{primer_link}}
{{cta_label}} {{from_name}} {{from_role}} {{from_phone}} {{asset_base}} {{optout_line}}
{{org_address}}`. An empty field aborts the draft and names what is missing — by design, so
nothing ships as `Hi ,`.

Keep `{{personal_line}}` a field, never generated copy. It is the only line that makes a cold
mail read as human; inventing it is how templated outreach gets spotted.

See `references/template-skeleton.md` for a Gmail-safe HTML skeleton.

When asked which templates exist, read the `name` / `kind` / `use` / `category` / `subject`
frontmatter of every file in `vault/Templates/` and report from that — never from memory. Flag
files whose `use:` line is missing, since nothing stops such a template being picked for the wrong
touch.

## Rendering

```bash
cd "${REACHER_HOME:-.}"
./python3 outreach_mail.py template \
  --template "vault/Templates/<name>.md" --to "someone@company.com" \
  --company "Acme" --contact-first "Jordan" --package-price "PHP 25,000" \
  --primer-link "https://..." --personal-line "..." \
  --org-address " · Metro Manila, Philippines" \
  --html --cid --create-draft        # add --cid only for the branded version
```

Without `--create-draft` it prints the render and stops — use that for review.

Pass every field the template references. A missing one aborts the render and returns
`missing_fields` instead of producing a mail with a hole in it — `--from-phone` is the one most
often forgotten, because the other signature fields have defaults.

To send a *template* test rather than an inbox reply, `send --short-id` does not apply: it only
accepts a ledger row in `DRAFT_READY`. Create the draft, then release it directly with
`svc.users().drafts().send(userId="me", body={"id": <draft_id>})` — and only on an explicit
instruction to send.

## Images: CID beats hosting

`--cid` embeds the referenced JPGs as `Content-ID` parts, so **nothing needs hosting**: no
public URL to create, no link to rot, no Drive-style viewer page. `{{asset_base}}file.jpg` is
rewritten to `cid:file` and the parts are attached inline.

Non-negotiable MIME shape — get this wrong and images arrive as paperclip attachments:

```
multipart/related            <- root MUST be related
  multipart/alternative
    text/plain               <- auto-generated fallback
    text/html                <- references cid:<stem>
  image/jpeg  Content-ID=<stem>   Content-Disposition: inline
```

Hosted images (`{{asset_base}} = https://host/dir/`) stay the alternative when the message
should stay small or clients should cache. Google Drive does **not** work — a Drive link opens
a viewer page, not image bytes. Raw GitHub, the org site, or an R2 bucket do.

## A poster is not a background image

Gmail strips CSS `background-image` from `<body>`/`<div>`; a "background" template arrives as
flat colour for many recipients. Slice the artwork instead: header band and footer band as
`<img>` in the flow, body as a solid colour sampled pixel-for-pixel from the artwork so it
reads continuous. Drop watermarks — they sit behind text, add hundreds of KB, and never render.

Optimise for **weight, not resolution**. Gmail's web client clips any message over roughly
102 KB ("Message clipped · View entire message"), and base64 inflates every binary part by a
third, so a 74 KB pair of JPGs becomes ~101 KB of payload before a single word of copy.

Budget: **images ≤ 25 KB combined**, whole message **≤ 50 KB encoded**, never above 102 KB.
Render the bands at 600 px wide (exactly the width the email displays at) and JPEG q72 — that
gives roughly 13 KB header + 7 KB footer, a ~35 KB message, and no visible loss on a decorative
band. Retina softness on a banner is not worth tripling the payload.

Measure the real thing instead of estimating: `scripts/message_size.py <message_id>` reports
`sizeEstimate`, the decoded MIME size, and how much of it is images.

## Verify before claiming it works

Run `scripts/verify_draft.py <draft_id>`: it pulls the draft's raw MIME, asserts the
related→alternative nesting, and checks every `cid:` reference resolves to a real part.
Always verify the copy **as received** too (labels `SENT`+`INBOX` on a self-send) — the send
call succeeding proves nothing about what left the building. On the received copy, an inline
image that Gmail reports with `attachmentId` is stored as an attachment: it will render inline,
but the client may also show a paperclip and a size chip, and forwarding to a different client
can drop the parts entirely.

Preview a render without a browser:
```bash
./.venv/bin/python -c "from weasyprint import HTML; HTML('preview.html', base_url='.').write_pdf('/tmp/p.pdf')"
pdftoppm -png -r 150 -singlefile /tmp/p.pdf /tmp/preview
```

## Pitfalls

- Root `multipart/mixed` (or images as siblings of the HTML) → clients show attachments. Use
  `multipart/related` at the root with the HTML inside a nested `alternative`.
- `data:` URI images are stripped by Gmail. Not an option.
- Sending needs an explicit instruction; `--create-draft` is the ceiling during review.
- Long HTML bodies go through a file or a Python call, never inline shell quoting.
- Send one test to your own mailbox and open it in Gmail web *and* mobile before a real send;
  mobile is where CID behaves differently and where a paperclip appears.
- There is no published spam threshold measured in KB. Size matters through ratio and payload
  shape: an image-to-text ratio near zero is the pattern filters punish. Keep the text substantial
  even in the branded version, and keep the images small.
- Two 51/25 KB inline images produce a 109 KB message — over the clip threshold on their own. If
  a received test shows "Message clipped", the artwork is what pushed it, not the copy.
