# Welder outbound outreach (n8n)

Adapted from the lead-response blueprint. The blueprint answered inbound leads. This one goes the other way: it takes a list of businesses that might hire a solo welder, reads each website, and drafts a call opener and a short follow-up email for you to review. Nothing sends itself.

## What it does

Reads rows with `status = new` from a Google Sheet tab called `Leads`. For each one it cleans the row, fetches the website, and pulls out the title, description, headings and about 3,500 characters of text. A local Ollama model writes one hook sentence about what the business actually does. A fixed template for the lead's segment (overflow, structural, shutdown, field, hiring) wraps that hook with your credentials. The result goes to a `Review Queue` tab as `pending`, and the lead row flips to `drafted` so a rerun skips it.

The model never writes claims about you. Tickets, insurance, phone and address come only from the `Client Config & Templates` node. If the hook is missing, too long, first person, has a link, makes a claim, or uses a number that is not on their site, it is dropped and the draft goes out without it, flagged in `review_notes`.

## Setup

Import `welder-lead-outreach.workflow.json` into n8n. Create a Google Sheet with two tabs named exactly `Leads` and `Review Queue`, and paste the header row from `leads-template.csv` and `review-queue-template.csv` into row 1 of each. Set the sheet ID in the four Sheets nodes, attach your Google Sheets credential, and attach an Ollama credential to `Ollama Chat Model` (it expects `qwen3.5:9b`, swap the model name if you run something else).

Then open `Client Config & Templates` and replace every `REPLACE_` value: your name, phone, home base, mobile line, tickets line, insurance line, and mailing address. The mobile line is one plain sentence about how you work as a mobile welder, for example that you bring your own rig and come to their shop or site. Write only what is true, since the workflow never invents claims about you. The draft is flagged `CONFIG NOT FILLED IN` until you do.

## Lead sheet columns

| Column | Notes |
|---|---|
| lead_id | Any unique value. Blank means one is made from business and city. |
| business, city, website, phone, email | Website can be bare (`acmefab.ca`). |
| segment | `overflow`, `structural`, `shutdown`, `field` or `hiring`. Anything else is guessed from the text and flagged. |
| tier | `A` maps to hiring when segment is blank. |
| email_published | `yes` only if the address is published by the business. |
| source_url | Page where you found that email. Required to draft an email. |
| no_solicit | `yes` if their site says no solicitation. Blocks the email. |
| posting | Short job title if they are hiring, used in the hiring template. |
| status | `new` to be picked up. Set to `drafted` by the workflow. |
| do_not_contact | `yes` skips the lead entirely. |

## Safety gates

Email drafts need a valid address, `email_published = yes`, a `source_url`, and no `no_solicit`. Otherwise the lead is phone only and you get the call opener. Every email carries your name, mailing address and a one line opt-out, which is what CASL asks for with business emails to published addresses. This is a build note, not legal advice, so check the current rules before you send volume.

Website URLs must be plain public http(s) hosts. Localhost, internal names, IP literals and URLs with credentials are refused. DNS rebinding is not handled, so run n8n somewhere without access to your private network. Page text is treated as data, and a regex tripwire blocks pages that try to instruct an AI.

## Phase 2 (disabled)

A schedule, an approved-rows reader, an IF, a Gmail draft creator and a status marker sit disabled at the bottom. It creates Gmail drafts only, never sends. It needs you to enable the nodes, set `review_status = approved`, fill `reviewed_by`, have an email channel, and have no existing draft id. You press send in Gmail.

## Using it

Call first, email second. The `call_opener` column is the script, and the email is the follow up after a call or voicemail. Aim for about 10 calls a day, and log every touch in your own notes.

## Credentials note for welders

Shops that say "CWB certified" usually mean the company holds W47.1 certification. A solo welder holds welder tickets by process and position, so write the `tickets_line` as what you actually hold and offer to weld under their procedures. Have your liability insurance certificate and WSIB clearance ready before the first reply, because that is the first thing a shop asks for.

## Testing

Put one or two fictional rows in `Leads` with `status = new` and press `Run Now`. Check that `Review Queue` gets a row, the lead flips to `drafted`, and nothing is sent anywhere.

## Keep lead data out of the repo

This folder holds the workflow and empty templates only. Real leads live in your sheet.

## Contact finder (second workflow)

`contact-finder.workflow.json` answers "who exactly do we email". Import it next to the outreach workflow, point both Google Sheets nodes at your sheet, and add a Header Auth credential for Apify (`Authorization: Bearer <your Apify token>`).

It reads the Leads tab, keeps High and Medium leads that have no named person yet, and runs the Apify actor `pequod-labs/company-decision-maker-finder` once per batch of 20 domains. The actor returns the owner or president, a verified email where one exists, a LinkedIn link, and its own send advice. Results land in a new `Contacts` tab (headers in `contacts-tab-template.csv`) for you to review. It never writes over Leads and never sends anything.

Cost: about $0.06 a domain plus $0.14 for each verified email, with nothing charged for domains where it finds nothing. The HTTP node sets `maxTotalChargeUsd=5` as a hard cap, and the picker stops at 80 domains per run.

Read the `email_kind` column before emailing anyone. An address a business published on its own site, or a role inbox like info@, is the safe default under CASL. A personal address from a database was not published by the business, so use it only if you are comfortable it counts as a business address for that person's role. Not legal advice.
