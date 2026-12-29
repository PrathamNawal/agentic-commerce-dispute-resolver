# Pilot scope: Fernhollow Outfitters

Fernhollow Outfitters is made up. So is every figure here: each one marked (A) is an assumption to be replaced with the merchant's own number before a real pilot.

## The problem, in the merchant's words

"More of our orders are placed by shopping assistants acting for the buyer. When something goes wrong we cannot tell whether the buyer asked for the wrong thing, the assistant did the wrong thing, or our listing misled it. Each case takes a while, two people answer the same question differently, and I only hear about a bad refund after it has gone."

## Current process

- About 120 disputes a month (A), arriving by email and Shopify return requests.
- Two support staff (A) look up the order, read the complaint, check the returns policy and decide: refund, replace or deny.
- About 12 minutes per case (A). Refunds over $200 go to the owner (A).
- No record of why a decision was made beyond the email thread (A).

## What the pilot does

- Reads orders, refunds and returns from Shopify, read-only, and opens one case per complaint.
- Suggests a decision with a reason and a draft reply.
- Applies fixed rules in code that always send a case to a person: amount over $200 or unknown, possible safety problem, unclear fault, undisclosed term, low policy confidence, policy calls for a person, refund amount that does not fit the purchase.
- Keeps an audit log of who decided what.
- Measures how often the suggestion matches the person's blind decision.

## What the pilot does not do

- It never moves real money. Refunds go to a sandbox or Stripe test mode, so staff still issue the real refund in Shopify.
- It does not write to Shopify, send email, or message buyers.
- It has no record of what the buyer's shopping assistant did. Shopify orders carry no such log, so cases say that evidence is missing. No rule sends a case to a person only because the log is missing, so a suggestion may be made without it.
- It does not convert currencies. A case with no USD amount goes to a person.
- It does not see returns or complaints that only exist by phone or email unless someone adds them to the complaints file.
- Its delivery-risk score is trained on made-up data and is advice only.

## Data needed

| Data | From | Why | Note |
|---|---|---|---|
| Order total, items, date, refunds | Shopify Admin API (`read_orders`) | amount still refundable | older than 60 days needs extra access (A, confirm with Shopify) |
| Return reason and notes | Shopify (`read_returns`) | the complaint | |
| Other complaints | CSV or JSON from support | the complaint | |
| Returns policy, in writing | Merchant | what the suggestion is based on | the pilot ships with a generic handbook that must be replaced |
| 100 recent decided disputes (A) | Merchant | check before going live | personal details removed first |

The connector asks Shopify for no customer, email or address fields. Emails and long numbers are removed from complaint text. Names and street addresses typed into a complaint are **not** reliably removed, and item names are copied as they are.

## Roles

| Who | Does | Access |
|---|---|---|
| Owner (merchant) | approves each step up, can use the kill switch | admin |
| Two support staff | decide cases | reviewer |
| Forward deployed engineer | runs the stack, reads the shadow report weekly | admin |
| Bookkeeper (A) | checks refunds against Shopify monthly | viewer |

## Risks

| Risk | What limits it |
|---|---|
| A confident wrong judgement skips a rule (for example a safety problem read as none) | shadow first; owner reads every safety case and samples others |
| Staff approve without reading | shadow is blind; later, spot-check 10 approvals a week (A) |
| Refunded twice: once by hand in Shopify, once by the system | pilot sends no real money; a real payment link is new work with its own review |
| Refunded twice: two complaints about one order (a return note and an email) become two cases | the cases share one refund limit, the second always waits for a person, and the reviewer sees the first. Refunds made outside this system after the case arrived are not seen until the next sync |
| Personal data in complaint text | scrubbing, access by role, delete the database at the end |
| Model service quota or outage | cases queue or fail and can be retried; staff keep the old process |
| Too few cases to conclude anything | report shows "too few cases" below 30 |

## From shadow to auto

The owner changes the level. Any step can be taken back at once, and the kill switch holds every case for a person. All thresholds are (A).

| Step | What happens | Evidence needed to move up |
|---|---|---|
| 1. `shadow` | suggestion hidden until the person decides | at least 100 blind decisions over 4 weeks or more; agreement at least 85% with the interval's lower end at least 75%; every safety case in the period was flagged by a rule |
| 2. `suggest` | suggestion shown, person decides every case | 4 weeks; at least 80% approved without edits; 20 approvals re-checked by the owner with at most 1 they would reverse |
| 3. `assist` | cases that fire no rule and need no refund close themselves | 4 weeks; 30 auto-closed cases sampled with no wrong outcome; no rise in repeat complaints |
| 4. `auto` | cases that fire no rule complete, refund included (sandbox in this pilot) | going further needs a real payment connector, a daily refund cap and a new review. Not part of this pilot |

## The one success number

**Blind agreement in shadow mode**: of the cases where a person decided without seeing the suggestion, the share where both chose the same decision (and, for refunds, the same amount). A blind reject names no decision, so it is left out and counted separately. Target: 85% or more over at least 100 cases (A). Measured by `GET /v1/shadow/report`, which gives a 95% interval and a breakdown by rule and reviewer. The two support staff also decide the same 20 practice cases on their own, to see how often people agree with each other. If they agree only 75% of the time, 85% from the system is not a sensible target and we revisit it.

Agreement is not the same as being right. The owner reviews the disagreements weekly and records who was right.

## What would make us stop

- Any refund sent twice, or without the approval the level requires.
- A safety case that no rule sent to a person.
- The audit log fails its chain check.
- Personal data we said we would not collect appears in cases.
- Agreement below 60% after 100 blind cases (A).
- Staff say it costs more time than it saves after 4 weeks.

On stop: turn the kill switch on, export the report, revoke the Shopify token, delete the database.
