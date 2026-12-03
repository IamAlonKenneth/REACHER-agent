---
name: sponsorship-outreach-campaigns
description: "Plan sponsor outreach: safe volume, tiers, templates."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [outreach, sponsorship, deliverability, campaign, gmail]
    related_skills: [email-triage, outreach-drafting, contact-database-import]
---

# Sponsorship outreach campaigns

## When to Use

- The user asks how many emails they can send, or whether bulk mail will land in spam.
- A sponsor push needs a plan: pace, targets, sequence and calendar.
- Year-long sponsor or per-event partner outreach has to be scheduled across a year.

## The agent owns the volume

The user runs this pipeline *because* the agent removes the emailing drudgery. Never answer a
volume or deliverability question by redistributing the work to people - no "have five officers
send 20 each from their own Gmail", no "do it manually from the org account". A per-mailbox API
send and a human clicking send produce identical signals to a receiving server, so spreading sends
across volunteers buys nothing and reads as the agent declining the job. The correct division is:

- **Agent:** personalisation, pacing, follow-up, bounce and reply handling, logging, suppression,
  daily digest.
- **Human:** writing the offer (what a sponsor gets for their money), answering replies, signing.

A multi-mailbox setup is only ever justified as a volume multiplier for genuinely large waves, and
even then the agent drives every mailbox - never as human labour.

## Hard limits

- **30 new contacts/day per mailbox** is the working ceiling, even where the provider allows 100.
  The provider cap is technical; the safe number is behavioural.
- **Warm-up ramp:** 10/day for two weeks on a mailbox with no history, then 20, then settle at 30.
  Never launch a campaign the day a mailbox is created.
- **Two touches per contact**, initial plus one follow-up 5-7 days later. A third cold touch is
  what generates complaints.
- **Follow-ups** may run to 30/day in addition to new contacts - they are lower risk.
- **Stop the wave at 3% bounce.** Past that, filtering applies to everything you send afterwards.

## Tier routing

Order by how reachable a human is, using the CRM register (`contact-database-import`):

- **Named person + phone:** call or message first. No spam folder on a phone number, and the call
  usually yields the real departmental address.
- **Named personal email:** the core of the campaign. Personalised, individually addressed.
- **Company mailbox / role inbox (`info@`, `partnerships@`):** background volume only, never the
  main effort.
- **Scraped free-mail brand accounts:** never cold. These carry spam traps and dead accounts;
  approach only through a warm intro.
- **No address:** look up by hand before the campaign. A guessed address is worse than a blank.

## Content rules for a first touch

- Plain text, 120-150 words, no images, no logo block, no tracking pixel.
- Zero attachments. Send the deck or primer as a link, or only after they reply.
- One link maximum and no URL shorteners.
- One ask with a number on it ("one of our three packages, from PHP X").
- One-line opt-out ("reply STOP and we won't write again") and honour it in the suppression list.
- Signed by a person with a role and a phone number.
- A designed image header belongs in the follow-up and deck version, not the first touch: a banner
  at the top of a cold email is the promotional-bulk pattern the filters are built to catch.

## Templates and merge fields

Campaign copy lives as a file - `vault/Templates/<name>.md`, frontmatter `subject:` line, body with
`{{merge_fields}}` - and is rendered per recipient by the tool's `template` subcommand. It previews
by default and only writes a Gmail draft with `--create-draft`; it has no send path at all.

```bash
python3 outreach_mail.py template --template "vault/Templates/<name>.md" \
  --to <address> --company "<org>" --contact-first "<name>" --package-price "PHP 25,000" \
  --primer-link "<url>" --personal-line "<one true sentence>" [--create-draft]
```

- **The renderer refuses to build a draft when a merge field is empty** and lists what is missing.
  Keep that guard: most CRM rows carry no contact name, and `Hi ,` is what makes a cold email read
  as bulk. Never neutralise it by defaulting every name to "Sir/Ma'am" across a wave.
- `personal_line` is supplied by the human or read from the CRM - never invented by the agent. It is
  the only line that makes a template look like a person wrote it.
- Templated mail obeys every limit above: 30/day, two touches, opt-out honoured.
- **Branded artwork without hosting:** `--html --cid` inlines each referenced image as a
  `Content-ID` part, so a poster-derived template needs no upload and no expiring link. The first
  touch still goes out plain text; the branded version is for replies and the deck.
- Never build an artwork "background" with CSS `background-image` - Gmail strips it and the mail
  arrives as flat colour. Slice the art into header/footer bands with a solid `bgcolor` between them.
- Gmail's own Canned Responses / templates are **not exposed by the API**; render from the files.

Mechanics, Gmail-safe HTML, the CID structure and its verification, the draft-verify-delete loop,
artwork slicing and rebuilding a template from a screenshot: `references/email-templates.md`.
For doing the work — poster to template, preview render, CID verification — load the
`email-templates` skill; this one owns volume, tiers and campaign sequencing.

## Honest expectations

Cold, personalised sponsorship mail returns roughly **3-8% replies**; role inboxes return less.
From ~370 named contacts expect 11-30 replies, 6-12 meetings and 2-5 closed sponsors. State this
range before the campaign starts - a plan implying more from a scraped list sets the user up to
read normal results as failure.

## Free unlocks to check before proposing any paid setup

- **Google for Nonprofits** - free Workspace on the org's own domain, which brings a real
  `partnerships@` address, DKIM, and a far higher ceiling than a consumer mailbox. Eligibility
  usually requires a registered nonprofit; student orgs often apply through the university or its
  foundation.
- **A domain** (cheap, annual) makes the org look institutional and makes the later move off a
  consumer address a config change rather than a migration.
- **University channels** - alumni offices, college partner lists, faculty introductions - convert
  better than cold mail and cost nothing.

## Always gate the first send

Build the queue with a dry-run: show the first ~10 personalised emails in Discord, get approval,
then release. Nothing leaves the mailbox on the agent's initiative - the same gate as
`outreach-drafting`'s explicit `send <short_id>`.

Any queue sender belongs in `tools/outreach_mail.py` next to `draft`/`send`, never in a separate
script: it must reuse the same OAuth identity, ledger and suppression list, or "who was already
mailed" splits across two sources of truth and a wave double-sends.

Load `references/campaign-calendar.md` for the annual cadence, wave targets and the questions to
ask each partner type.

## Pitfalls

- Answering a deliverability question with a human-workaround invites the correction "that defeats
  the purpose of you, the agent". Lead with what the agent will automate, then name the small
  residual human role.
- Never promise inbox placement. Anyone who does is selling something; the honest answer is that
  list quality, volume pattern and content decide it.
- A brand-new consumer mailbox sending at the provider ceiling is the textbook spam signature - it
  risks losing the account, and with it the whole pipeline, not just the campaign.
- Bulk unsolicited mail through a consumer mailbox violates the provider's own terms; frame the
  risk as account suspension, not merely a spam folder.
- Check the sending identity before building a queue: the mailbox may be a test account scheduled
  for replacement (see `email-triage` -> sending identity).
- Local law applies to commercial email even for a student org - keep an opt-out line and a
  suppression list, and do not mail scraped addresses that never asked to hear from you.
