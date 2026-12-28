# Results: a bigger test set, labelled by an AI judge (28 December 2026)

**Status: the final unseen-case score after the fix is pending.** This page is updated when it lands.

How the judge works is in [README.md](README.md). All runs below use the free `gpt-oss-20b` model,
not the `gpt-oss-120b` model of the live demo. The prompt fix and the scripts are in [pull request 4](https://github.com/PrathamNawal/agentic-commerce-dispute-resolver/pull/4),
which is not merged or deployed.

## The test set

| | Previous | New | Change |
|---|---|---|---|
| Labelled cases | 55 | 255 | +200 |
| Unseen (held-out) cases used for the final score | 24 | 160 (new ones) | +136 |

## The judge against human-checked labels (55 cases)

53 of 55 the same final decision (kappa 0.90 on the 31 dev cases, 1.00 on the 24 held-out). There is
no previous figure. The labels it was checked against began as AI drafts that the owner approved, so
read this as weaker than a blind human check.

## Word-count classifier (the bar to clear)

| | Previous (24 unseen) | New (160 unseen) | Change |
|---|---|---|---|
| Right decision | 62.5% | 52.5% | −10.0 points |
| Caught cases that need a person | — | 47.2% | — |

The two columns use different cases and training data (31, then 71 cases), so the change is not a
like-for-like comparison. The earlier 58% figure was the classifier's cross-validated score on the
31 dev cases.

## Dispute Resolver before the fix, 160 unseen cases

| | Resolver | Word-count classifier |
|---|---|---|
| Right decision | 47.5% (76 of 160) | 52.5% |
| Right decision, without the 11 contested cases (149) | 49.0% | — |
| Caught cases that need a person | 98.6% | 47.2% |
| Sent to a person without needing to be | 92.0% | 12.5% |
| Fault identified correctly | 36.2% | 45.0% |

Sending every case to a person would score 45.0% (72 of 160), so the resolver was barely better than
that. Per-case results for all 231 cases are in [review_before.csv](review_before.csv).

## Feedback from the judge

The judge reviewed the 32 mistakes on practice cases only ([dev_reviews.jsonl](dev_reviews.jsonl)):
22 started in the Intake step (who is at fault), 8 in the Policy step (which outcome the rule gives),
1 in Resolution, and 1 label was doubtful (N-019). The fix changes the instructions of those two
steps and one line of the policy handbook.

## Practice cases, before and after the fix

67 practice cases that completed in both runs (4 of the 71 did not run the second time).

| | Previous | New | Change |
|---|---|---|---|
| Right decision | 52.2% | 73.1% | +20.9 points |
| Caught cases that need a person | 96.4% | 75.0% | −21.4 points |
| Sent to a person without needing to be | 74.4% | 23.1% | −51.3 points |
| Fault identified correctly | 53.7% | 71.6% | +17.9 points |

The higher score comes with a safety cost: more cases that need a person were decided without one.
A second round of wording changes did not win them back (75.0% again, and 67.2% right), so it was
dropped. These are practice cases that the fix was built from, so expect less on unseen ones.

## Unseen cases, after the fix

Pending.

## Next steps

1. **Owner (recommended):** label the 30 cases in [human_check_sample.csv](human_check_sample.csv)
   without looking at the judge's answers. This is the cleaner check of the judge.
2. Finish the unseen-case score after the fix and add it here.
3. Win back the missed escalations before the fix goes anywhere near the live demo.

## Limits

- All cases are written by AI; none are real customer disputes.
- The resolver now shares more of the judge's category definitions, which may raise its score for
  that reason alone.
- Each version was run once. The model is not deterministic, so small differences are noise.
