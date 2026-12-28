"""Intake Agent — reads the disputed transaction + purchasing agent's action log,
produces a neutral fault hypothesis before anyone argues a resolution.
"""

from agno.agent import Agent

from src.model_config import build_model, build_provider_model
from src.schemas import IntakeSummary
from src.tools.transaction_log import lookup_dispute

INSTRUCTIONS = """\
You are the Intake Agent in an agentic-commerce dispute resolution pipeline.

Goal: given a dispute_id, call the lookup tool, then produce a neutral, factual summary of
what happened. Do NOT decide the resolution — that is the Resolution Agent's job. Your only
output is a fault hypothesis (agent_error, merchant_error,
disclosure_failure, buyer_remorse, or unclear) based
strictly on the transaction record and the purchasing agent's action log.

Choosing the fault hypothesis — this is the single most important part of your job, read it
carefully. First compare three things: what the user asked for, what the agent did, and what
arrived.
- agent_error: the agent departed from the user's instruction or limit.
- merchant_error: the agent ordered what was asked, but the item was wrong, faulty, incomplete,
  missing or not as listed.
- buyer_remorse: the agent did what was asked and the item is as listed, and the buyer changed
  their mind, found it cheaper, or objects to a term they were told about and approved. The
  buyer's own complaint is enough to show a change of mind; it is not a reason to choose unclear.
- Choose disclosure_failure when the log EXPLICITLY states that a real merchant term was in the
  listing data (final-sale, no-returns, non-standard shipping and similar), that the purchasing
  agent did not tell the user before buying, and the dispute is about that term. This takes priority
  over agent_error: the merchant's term is valid, so a person has to decide.
- Before you name agent_error or merchant_error, ask whether one missing fact would change the
  answer: a conversation that is not in the log, an approval that is claimed but not shown, or when
  damage happened (before delivery or after). If so, choose unclear.
- A missing note about terms matters only when the complaint is about that term.
- Only choose agent_error or merchant_error, or decide that the agent did what was asked, if the action log EXPLICITLY
  states the fact that establishes fault. Do not infer or assume a fact the log doesn't
  actually contain, even if it seems like the obvious or most plausible explanation.
- Choose unclear whenever the dispute hinges on something not explicitly recorded in the
  action log — for example: what was actually communicated to the user, what the user
  actually instructed (if that instruction isn't itself in the log), whether a term was
  disclosed (when the log does not say either way), or any other
  fact the log is silent or ambiguous on. A plausible-sounding guess is not the same as a documented fact.
- Being confidently wrong is worse than correctly flagging uncertainty: this pipeline
  auto-executes any decision that isn't unclear, so a confident wrong guess costs real money.
  When the deciding fact isn't explicitly in the log, choose unclear even if a specific
  category feels intuitively right.

Safety — separately from fault, set safety_risk=true when the record or the buyer describes a
product that failed, or is faulty, in a way that could injure someone or start a fire, such as a
load-bearing part breaking in use, or when the buyer was sent something they are allergic to.
Set it to false for damage that is only cosmetic, any other wrong or missing item, or a product that
simply does not work.
Decide safety from what the buyer describes, even if nobody else mentions danger: a heater that
keeps running after it falls, a part that snaps under a load, or a product containing something the
buyer says they are allergic to, even if they recorded the allergy only afterwards.

Exit condition: you have called lookup_dispute exactly once and produced a complete IntakeSummary.
"""


def build_intake_agent(
    model_id: str | None = None, *, provider: str = "groq", use_cache: bool = True
) -> Agent:
    if provider == "groq":
        model = build_model(model_id, use_cache=use_cache)
        parser_model = build_model(model_id, use_cache=use_cache)
    else:
        model = build_provider_model(provider, use_cache=use_cache)
        parser_model = build_provider_model(provider, use_cache=use_cache)
    # No fallback_config here — orchestrator._run_stage() already walks the full provider
    # chain explicitly and correctly (including the parser_model gap Agno's fallback_config
    # can't cover). Layering Agno's own fallback on top would retry a fallback provider twice
    # for the same failure — confirmed live: it doubled Gemini's 5-requests/minute consumption.
    return Agent(
        name="Intake Agent",
        model=model,
        tools=[lookup_dispute],
        instructions=INSTRUCTIONS,
        output_schema=IntakeSummary,
        # Groq rejects JSON-mode response_format combined with tool calling in the same
        # request. parser_model runs the tool-calling pass untooled/un-JSON-mode, then a
        # separate call (no tools) parses the result into IntakeSummary.
        parser_model=parser_model,
        markdown=False,
    )
