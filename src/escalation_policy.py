"""Decides in code, not in a prompt, when a dispute must go to a person.

The model's own `requires_human_review` flag can add an escalation but can never remove one.
The amount comes from the transaction record, never from anything a model wrote.

What this does not cover: some rules read a judgement a model made (is fault unclear, was a term
undisclosed, is the product dangerous, is policy confidence low). If the model is confidently
wrong there, those rules cannot fire. That is
measured by must-escalate recall in evals/, not guaranteed here. The amount rule has no such gap.
"""

import math
from dataclasses import dataclass, field

from src.schemas import IntakeSummary, PolicyFinding, Resolution

REVIEW_THRESHOLD_USD = 200.0


@dataclass(frozen=True)
class EscalationCheck:
    required: bool
    rules_fired: list[str] = field(default_factory=list)
    reason: str | None = None
    model_flagged: bool = False  # what the model asked for, kept so the two can be compared


def _amount(record: dict) -> float | None:
    """The disputed amount, or None if the record has no usable one."""
    value = (record.get("transaction") or {}).get("amount_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def check_escalation(
    record: dict, intake: IntakeSummary, policy: PolicyFinding, resolution: Resolution
) -> EscalationCheck:
    fired: list[tuple[str, str]] = []

    amount = _amount(record)
    if amount is None:
        fired.append(("amount_unknown", "the record has no valid transaction amount"))
    elif amount > REVIEW_THRESHOLD_USD:
        fired.append(("amount", f"the amount (${amount:.2f}) is over ${REVIEW_THRESHOLD_USD:.0f}"))
    if amount is not None and resolution.amount_usd is not None and not 0 <= resolution.amount_usd <= amount:
        # Seen live on D-008: a suggested refund of $400 for a $340 purchase.
        fired.append(("bad_refund_amount", f"the suggested refund (${resolution.amount_usd:.2f}) does not fit the ${amount:.2f} purchase"))
    if intake.safety_risk:
        fired.append(("safety", "the product may be dangerous"))
    if intake.fault_hypothesis == "unclear":
        fired.append(("unclear_fault", "it is unclear who is at fault"))
    if intake.fault_hypothesis == "disclosure_failure":
        fired.append(("undisclosed_term", "the buyer was not told about a term before the purchase"))
    if policy.confidence == "low":
        fired.append(("low_confidence", "confidence in the policy match is low"))
    if policy.supports_resolution == "escalate":
        # Resolution cannot answer "escalate", so without this the policy's own instruction to
        # involve a person would be dropped and the case auto-resolved.
        fired.append(("policy_escalates", "the policy itself calls for human review"))
    if resolution.requires_human_review and not fired:
        fired.append(("model_flag", resolution.escalation_reason or "the model asked for review"))

    reason = "; ".join(text for _, text in fired)
    return EscalationCheck(
        required=bool(fired),
        rules_fired=[name for name, _ in fired],
        reason=reason[:1].upper() + reason[1:] if reason else None,
        model_flagged=resolution.requires_human_review,
    )
