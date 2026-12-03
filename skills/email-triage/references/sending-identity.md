# Switching the sending mailbox

The pipeline is mailbox-agnostic: ledger, CRM registers, tiers, categories, suppression list and
Discord threads all carry over. Only the OAuth identity moves.

## Procedure

1. **Obtain the new mailbox.** Workspace on the org's own domain is the goal - Workspace Business
   Starter is a small per-user monthly cost, or free through Google for Nonprofits if the org
   qualifies. A second consumer Gmail inherits the same ceilings.
2. **Create a fresh Cloud project**, enable the Gmail API, configure the OAuth consent screen, and
   create an **OAuth client: Desktop app**; download `credentials.json`. Do not build on a project
   that has been shut down - restore it from *Resources pending deletion* or start clean.
3. **Swap the files.** Replace `tools/credentials.json`, delete `tools/token.json`, then run
   `python3 outreach_mail.py auth`. Confirm the printed address is the new mailbox.
4. **Warm up.** 10 new contacts/day for two weeks, then 20, then 30. Never launch a campaign on the
   day the mailbox is created.

## Checklist before the first campaign on the new mailbox

- [ ] `auth` prints the intended address
- [ ] token regenerated and the old one deleted
- [ ] two-week warm-up completed
- [ ] suppression list carried over (opt-outs are per organisation, not per mailbox)
- [ ] SPF/DKIM alignment verified if the mailbox sits on a custom domain
- [ ] dry-run of the first ~10 sends approved in Discord

## Cost notes worth restating

- Gmail API calls are free; no billing account is required for sending or reading mail.
- A Cloud project is required only to host the OAuth client, and unused services bill at zero.
- The real recurring cost is the mailbox subscription, plus the domain if using one.
