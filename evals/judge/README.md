# LLM-as-a-judge labelling

An Opus judge writes the gold labels for Dispute Resolver cases. The judge is never the model being
scored.

## Design

| Choice | Why |
|---|---|
| The judge sees only the case record (`tools.py`, `FIELDS`) | It cannot copy an existing label or a resolver answer |
| The judge decides facts (fault, safety risk, remedy); code decides escalation (`tools.label`) | The same escalation rule the product uses, applied the same way every time |
| Written rubric with fixed categories ([rubric.md](rubric.md), also the judge prompt) | Repeatable, and a person can dispute a line of it |
| Two independent passes; a third Opus pass settles disagreements and marks arguable cases `contested` | Shows where the answer is not clear-cut |
| Cases written by a different model (Sonnet) with no labels; dev/held-out split set in code before labelling | The judge does not grade its own writing or pick the test set |

## Calibration against human-checked labels (55 cases)

The rubric was not changed after this.

| Comparison | Same final decision | Cohen's kappa |
|---|---|---|
| Each pass vs human, dev (31) | 29 of 31 | 0.90 |
| Each pass vs human, held-out (24) | 24 of 24 | 1.00 |
| Pass A vs pass B (55) | 54 of 55 | 0.97 |

The two misses: D-001 (human: replace; judge: escalate) and D-019, expired snacks (human: replace;
judge: escalate as food safety). D-019 is an open policy question.

**Limits.** The human labels began as AI drafts that the owner reviewed and approved, so agreement is
probably higher than it would be against labels written from scratch. For a clean check, fill in the
last column of [human_check_sample.csv](human_check_sample.csv) (30 held-out cases, no judge
answers shown). This has not been done yet.

## The 200 new cases (`data/disputes_v2.json`)

- 160 held-out, 40 dev. All written by AI; none are real customer disputes.
- Two passes agreed on the final decision in 190 of 200 (kappa 0.93), on fault in 194 (0.96), on
  safety in 198 (0.96).
- 16 cases differed somewhere and were adjudicated; 15 are marked contested. They stay in the set,
  and results are reported with and without them.
- Held-out answers: escalate 72, refund 53, deny 24, replace 11.

## Reproduce

The scripts named below are in [pull request 4](https://github.com/PrathamNawal/agentic-commerce-dispute-resolver/pull/4) until it is merged.

```
python -m evals.judge.tools CASES.json --packet packet.jsonl     # what the judge is shown
python -m evals.judge.tools CASES.json --verdicts pass_a.jsonl pass_b.jsonl
python -m evals.judge.build_dataset evals/judge/unlabelled_cases.json
python -m evals.judge.baseline_v2                                # word-count classifier
```

Judge verdicts are stored as `pass_a.jsonl`, `pass_b.jsonl`, `adjudication.jsonl` and
`calibration/`. The judge ran as Claude Code agents, not through a paid API.

Scoring the resolver: push to a `claude/bench-*` branch; `.github/workflows/bench.yml` runs the
cases in `bench/jobs.json` on free GitHub runners with `gpt-oss-20b`.
