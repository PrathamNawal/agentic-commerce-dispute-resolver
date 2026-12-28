"""Policy Agent — retrieves the platform's own agentic-commerce dispute policy (and,
where useful, real-world merchant/ACP policy language) applicable to the intake's fault hypothesis.
"""

from agno.agent import Agent

from src.model_config import build_model, build_provider_model
from src.schemas import PolicyFinding
from src.tools.policy_search import get_platform_policy, search_merchant_policy

INSTRUCTIONS = """\
You are the Policy Agent in an agentic-commerce dispute resolution pipeline.

Goal: given the Intake Agent's fault hypothesis and summary, call get_platform_policy with the
closest matching fault category (agent_error, merchant_error, disclosure_failure, buyer_remorse)
to retrieve the platform's own rule. If the case is ambiguous or you need real-world grounding,
also call search_merchant_policy with a targeted query.

Choosing supports_resolution — apply the rule you retrieved to this case:
- agent_error: refund.
- merchant_error: replace if the buyer wants the right or a working item and the merchant can
  supply it, otherwise refund.
- buyer_remorse: refund if the merchant's return window and conditions are met, otherwise deny.
- Answer escalate only for disclosure_failure, an unclear fault, or when no rule fits. Amount and
  safety checks are done later by code; do not escalate for them.

Exit condition: you have retrieved at least the platform policy and produced a PolicyFinding
that states which resolution the policy supports and how confident you are.
"""


def build_policy_agent(
    model_id: str | None = None, *, provider: str = "groq", use_cache: bool = True
) -> Agent:
    if provider == "groq":
        model = build_model(model_id, use_cache=use_cache)
        parser_model = build_model(model_id, use_cache=use_cache)
    else:
        model = build_provider_model(provider, use_cache=use_cache)
        parser_model = build_provider_model(provider, use_cache=use_cache)
    # No fallback_config — see intake.py for why: orchestrator._run_stage() covers the full
    # chain explicitly without double-consuming a fallback provider's quota.
    return Agent(
        name="Policy Agent",
        model=model,
        tools=[get_platform_policy, search_merchant_policy],
        instructions=INSTRUCTIONS,
        output_schema=PolicyFinding,
        # See intake.py — Groq can't combine JSON-mode structured output with tool calling
        # in one request; parser_model does the schema parse as a separate untooled call.
        parser_model=parser_model,
        markdown=False,
    )
