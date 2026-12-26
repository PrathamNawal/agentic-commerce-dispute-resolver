import pytest

from src.escalation_policy import check_escalation
from src.schemas import IntakeSummary, PolicyFinding, Resolution


def check(amount=50.0, fault="merchant_error", confidence="high", supports="replace", flag=False, record=None, refund=None, safety=False):
    return check_escalation(
        {"transaction": {"amount_usd": amount}} if record is None else record,
        IntakeSummary(dispute_id="X", fault_hypothesis=fault, safety_risk=safety, summary="s", key_facts=[]),
        PolicyFinding(applicable_policy="p", policy_source="s", supports_resolution=supports, confidence=confidence),
        Resolution(decision="refund", requires_human_review=flag, amount_usd=refund, rationale="r", buyer_response_draft="b"),
    )


def test_a_clear_small_case_is_not_escalated():
    assert not check().required


@pytest.mark.parametrize("amount,expected", [(199.99, False), (200.0, False), (200, False), (200.01, True), (5000, True)])
def test_amount_rule_is_strictly_over_200(amount, expected):
    assert check(amount=amount).required is expected


@pytest.mark.parametrize("kwargs,rule", [
    ({"fault": "unclear"}, "unclear_fault"),
    ({"safety": True}, "safety"),
    ({"fault": "disclosure_failure"}, "undisclosed_term"),
    ({"confidence": "low"}, "low_confidence"),
    ({"supports": "escalate"}, "policy_escalates"),
    ({"amount": 340.0}, "amount"),
])
def test_each_rule_fires_even_when_the_model_says_no_review(kwargs, rule):
    result = check(**kwargs, flag=False)
    assert result.required and result.rules_fired == [rule] and not result.model_flagged


@pytest.mark.parametrize("record", [
    {}, {"error": "no dispute found"}, {"transaction": None}, {"transaction": {}},
    *({"transaction": {"amount_usd": bad}} for bad in (None, "340", float("nan"), float("inf"), -5, True)),
])
def test_an_unusable_amount_goes_to_a_person(record):
    assert check(record=record).rules_fired == ["amount_unknown"]


def test_the_model_can_add_a_review_but_the_reason_names_every_rule():
    assert check(flag=True).rules_fired == ["model_flag"]
    both = check(amount=340.0, fault="unclear")
    assert "over $200" in both.reason and "unclear" in both.reason


@pytest.mark.parametrize("refund,expected", [(None, False), (0, False), (14.0, False), (50.0, False), (50.01, True), (-5, True), (float("nan"), True)])
def test_a_refund_must_fit_the_purchase(refund, expected):
    assert check(amount=50.0, refund=refund).required is expected
