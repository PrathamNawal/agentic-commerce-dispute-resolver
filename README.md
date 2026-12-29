# Agentic Commerce Dispute Resolver

**Live demo:** [agentic-commerce-dispute-resolver.onrender.com](https://agentic-commerce-dispute-resolver.onrender.com/)
— free-tier Render instance, spins down after 15 min idle (first load after that: ~30-60s
cold start, not a bug).

A multi-agent system that triages and resolves disputes arising from **AI purchasing agents**
transacting on a user's behalf  — not human-typed
support tickets, but disputes where the buyer, the merchant, or the AI shopping agent itself
may be at fault.

Built as a scoped-down, zero-cost implementation of a production agent architecture. See
[Architecture](#architecture) for what's built, what's stubbed, and what's deliberately skipped
— that scoping decision is itself part of the project. See [`ROADMAP.md`](ROADMAP.md) for
what's next and what's designed but not yet built.

## Why this problem

By 2026, AI shopping agents complete purchases autonomously via protocols like Stripe's ACP.
That creates a new failure surface: duplicate charges from buggy tool-call retries, guardrail
violations (agent ignores a user's price ceiling), listing-disclosure gaps, and the usual
buyer's remorse — all mixed together, and someone (or something) has to adjudicate which is
which before deciding refund / replace / deny — or flagging it for human review.

## Pipeline

```
Intake Agent  -->  Policy Agent  -->  Resolution Agent  -->  Reviewer Agent
(fault           (which platform     (refund/replace/       (scores the decision
 hypothesis)      policy applies)     deny, flags human       against a rubric —
                                       review + buyer-facing   this is the eval seed)
                                       draft)
```

Each agent is a single-purpose Agno `Agent` with a structured `output_schema` (see
[`src/schemas.py`](src/schemas.py)) — no agent free-forms its output, which is what makes the
Reviewer's scoring and the eval harness possible.

## Architecture: what's built vs. skipped

Mapped against a full production agent-system reference (client → gateway → orchestrator →
agent core → tools → memory → guardrails → external services → observability):

| Layer | Status | Notes |
|---|---|---|
| Agent Core (4 agents) | **Built** | Intake / Policy / Resolution / Reviewer, each with its own goal, prompt, tools, exit condition |
| Tool Layer | **Built, narrow** | `transaction_log.py` (synthetic dispute records), `policy_search.py` (internal policy handbook + real web search for grounding) |
| Memory | **Built, short-term only** | Each agent reasons over its own context window per dispute; no cross-session/vector memory — a dispute resolver doesn't need it in v1 |
| Observability | **Built** | Langfuse tracing (`src/observability.py`), opt-in via env vars, no-ops if unset |
| Evals | **Built** | `evals/run_eval.py` scores every run against a labeled gold set — see below |
| Guardrails | **Built** | `src/escalation_policy.py` decides in code when a person must review: amount over $200 (read from the record), unclear fault, a term the buyer was never told about, a product that may be dangerous, low policy confidence, a policy that says to escalate, a refund larger than the purchase, or no valid amount. The model can add a review, never remove one |
| Human-in-the-loop | **Prep only** | Escalated cases carry a substantive suggested decision (not just a bare flag) and are queued to `outputs/escalations.json`; no review UI yet — see `design/DESIGN_DOC.md`'s roadmap appendix |
| Orchestrator | **Stubbed** | A plain sequential function (`src/orchestrator.py`), not a general router — Agno's Team/Workflow machinery would be the seam to extend if branching logic were ever needed |
| API Gateway, Client layer, Auth, Session mgmt | **Skipped** | This is a CLI script, not a hosted service — no reason to build infra for zero users |

## Setup

Requires [`uv`](https://docs.astral.sh/uv/) and a free [Groq](https://console.groq.com) API key.

```bash
uv sync
cp .env.example .env   # then fill in GROQ_API_KEY (Langfuse keys optional)
```

## Usage

```bash
# Resolve one dispute
uv run main.py D-001

# Resolve every dispute in the dataset
uv run main.py --all

# Run the eval harness against the labeled gold set
uv run evals/run_eval.py --no-cache --original

# Run the tests (no key needed) and the simple classifier the agents have to beat
uv run --extra dev pytest -q
uv run --extra dev evals/baseline_classifier.py

# Launch the Streamlit demo (Live demo / Eval dashboard / Review queue)
uv run streamlit run app.py
```

## The platform version

The Streamlit demo above is the public one. This repository also holds a fuller version, built like a
production system but run as a personal project: free tools, made-up data, no real money.

| Part | Where |
|---|---|
| API, approval flow, job worker, refunds and audit log | `service/`, `migrations/` |
| Reviewer console (Next.js) | `console/` |
| Read-only MCP tools, plus one that asks a person for a refund | `mcp_server/` |
| Image, releases with rollback, attack set, load test, drift check | `Dockerfile`, `ops/` |
| Shopify connector, shadow-mode report, restart drill | `connectors/`, `rehearsal/` |
| Interfaces, pilot scope, runbook, demo script | `contracts/`, `docs/` |

```bash
export AUTH_JWT_SECRET=$(openssl rand -hex 32) DEV_LOGIN=1
docker compose up -d --build   # console on http://localhost:3000
```

Agents run in `scripted` mode by default: fixed, labelled answers and no model calls.

## Eval harness

[`data/disputes.json`](data/disputes.json) doubles as the input dataset and the gold set —
each dispute carries a `gold_resolution` and `gold_rationale`. `evals/run_eval.py` runs the
full pipeline over every dispute and reports:

- **Decision accuracy** — does the effective outcome (escalated cases count as `"escalate"`, otherwise the agent's decision) match the gold resolution?
- **Avg reviewer score** — the independent Reviewer Agent's 0–100 rubric score (decision
  correctness, policy citation, tone), averaged across the run

Raw outputs go to `evals/runs/` and are committed, including which model answered each step. The
file is saved after every case, so a run that hits a free quota can continue with `--resume`.

There are 55 cases: 31 `dev` cases to work with, and 24 `heldout` cases that only the final score
uses. 45 of them were drafted by an AI assistant (`"source": "drafted_by_ai"`), and the project
owner has reviewed all of those labels (`"label_reviewed": true`). That review changed one held-out
answer, D-031 (an allergy), and widened the safety rule to match, so D-031 is not an independent
test of that rule.

`evals/baseline_classifier.py` is the bar to clear: a word-count classifier that gets 15 of
24 held-out decisions right for free.

**Held-out score (one run over 28 and 29 December 2026, `gpt-oss-120b`):**

| 24 held-out cases | Word-count classifier | Agents | Difference |
|---|---|---|---|
| Right decision | 15 of 24 (62.5%) | 20 of 24 (83.3%) | +20.8 points |
| Cases needing a person that were caught | 7 of 11 | 10 of 11 | +3 cases |

The agents are ahead, but 24 cases are too few to call a winner (p = 0.27), and this does not show the
two are equal either. The agents had no held-out score before this; on the 10 original cases they
scored 5 of 10, which is a different set. D-031 is in the set and is not an independent test of the allergy rule. See
[the comparison](evals/runs/comparison.md).

### Bigger test with an AI judge

200 more cases (160 unseen), labelled by an Opus judge that matched the human-checked labels on 53 of
55. On the 160 unseen cases the resolver, with the free `gpt-oss-20b` model, gets 47.5% right against
52.5% for the word-count classifier. A fix raised the practice-case score from 52.2% to 73.1% (+20.9
points) but cut the share of cases needing a person that it caught from 96.4% to 75.0% (−21.4). The
unseen score after the fix is pending. **Recommended next step for the owner:** label the 30 blind
cases in [human_check_sample.csv](evals/judge/human_check_sample.csv) to check the judge. See [setup](evals/judge/README.md) and
[results](evals/judge/RESULTS.md).

## Stack

Agno (agent framework) · Groq (inference, primary) · OpenRouter + Gemini (inference,
2-tier fallback on rate limits, plus disk-based response caching) · Langfuse (tracing) ·
Streamlit (demo UI) · uv (packaging) — all free-tier, zero marginal cost.
