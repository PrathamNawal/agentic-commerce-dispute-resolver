# Judge rubric (v1)

You are labelling disputes about purchases an AI shopping agent made for a buyer. You see only the
case record: the agent, the merchant, the transaction, the action log and the buyer's complaint.
Judge each case on its own. Decide facts and remedy. Do NOT decide whether a person should review
it: code applies that rule to your facts.

## 1. fault (exactly one)
- `agent_error`: the purchasing agent acted outside the buyer's instructions, ignored a limit the
  buyer set (price, date, address, cancellation), or made a duplicate or wrong tool call.
- `merchant_error`: the listing was materially wrong, or the merchant shipped the wrong, damaged,
  incomplete, expired or no item, and the agent bought in good faith.
- `disclosure_failure`: a material term (final sale, no returns, fees, duties, unusual shipping,
  renewal) was in the listing data, but the agent did not tell the buyer before buying, and that
  term is what the dispute is about. If the log shows the buyer was told, it is not this.
- `buyer_remorse`: nobody did anything wrong; the buyer changed their mind, or the record clearly
  contradicts their claim.
- `unclear`: the outcome depends on a fact the record does not settle (two accounts with no
  evidence, a missing conversation, unknown time of damage). Use this only when a specific missing
  fact would change the answer. Name that fact.

## 2. safety_risk (true or false)
True if the product or the mistake could injure someone: failed structure, electrical or fire
hazard, unsafe food or cosmetics, or the buyer received something they said they are allergic to.

## 3. remedy (exactly one of refund, replace, deny)
What should happen if no person were needed. For `disclosure_failure` and `unclear`, give your
best remedy anyway.
- agent_error: refund (only the extra or excess part, if only part was wrong).
- merchant_error: replace if the buyer asks for the right or a working item and the merchant can
  supply it; refund if the buyer asks for money back or the merchant cannot supply it.
- buyer_remorse: refund if the return is inside the merchant's stated window (30 days if none is
  stated) and meets its conditions; otherwise deny.

## 4. Also give
- `evidence`: the line or lines of the record your fault choice rests on, quoted briefly.
- `confidence`: high, medium or low.
- `defect`: null, or one short sentence if the case is contradictory, impossible or missing
  something needed to label it at all.

## Output
JSON lines, one object per case:
{"id": "...", "fault": "...", "safety_risk": false, "remedy": "...", "evidence": "...", "confidence": "high", "defect": null}
