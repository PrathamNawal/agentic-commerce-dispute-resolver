# Agents against the classifier

24 shared cases (0 dev, 24 held-out), 1 agent run(s).
- eval_planned_heldout_run1.json: openai/gpt-oss-120b, code 5d5dc3757423, 24 of 24 cases

## Agents

- Decision accuracy: 83%, 95% interval 64% to 93%, n=24
- Must-escalate recall: 91%, 95% interval 62% to 98%, n=11

## Classifier

- Decision accuracy: 62%, 95% interval 43% to 79%, n=24
- Must-escalate recall: 64%, 95% interval 35% to 85%, n=11

## Paired on decision (exact McNemar)

- eval_planned_heldout_run1.json: only agents right 9, only classifier right 4, p=0.267

## Verdict

**The sample is too small to call a winner** on 24 cases: not every run shows the same difference at p < 0.05. This does not show the two are equal.
