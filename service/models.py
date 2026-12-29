"""Request shapes, the API error type and how rows become response bodies."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

STATES = ("queued", "running", "awaiting_review", "approved", "rejected", "refunding", "closed", "failed")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


MAX_AMOUNT_USD = 1_000_000_000
MAX_RECORD_BYTES = 100_000


def whole_cents(value: float) -> bool:
    return Decimal(str(value)) * 100 % 1 == 0


class Transaction(BaseModel):
    model_config = ConfigDict(extra="allow")
    item: str = Field(min_length=1, max_length=500)
    # Optional on purpose: a case without a usable amount is escalated, not refused.
    amount_usd: float | None = Field(default=None, ge=0, le=MAX_AMOUNT_USD, allow_inf_nan=False, strict=True)
    # Every amount is paid as US dollars, so an amount in another currency is refused. Missing means USD.
    # Without an amount nothing can be paid, so the case is taken and a person decides.
    currency: str | None = Field(default=None, max_length=10)
    order_ref: str | None = Field(default=None, max_length=200)

    @field_validator("amount_usd")
    @classmethod
    def _payable(cls, value):
        if value is not None and not whole_cents(value):
            raise ValueError("must be a whole number of cents")
        return value

    @model_validator(mode="after")
    def _dollars(self):
        if self.amount_usd is not None and (self.currency or "USD").upper() != "USD":
            raise ValueError("amount_usd must be US dollars; leave it out for another currency")
        return self


class Record(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = Field(default=None, max_length=200)
    merchant: str = Field(min_length=1, max_length=500)
    transaction: Transaction
    agent_action_log: list[str] = Field(max_length=200)
    dispute_reason: str = Field(min_length=1, max_length=5000)


class CaseIn(BaseModel):
    external_id: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=100)
    record: dict


class DecisionIn(BaseModel):
    action: Literal["approve", "edit", "reject"]
    decision: Literal["refund", "replace", "deny"] | None = None
    amount_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    note: str | None = Field(default=None, max_length=2000)
    version: int


class SettingsIn(BaseModel):
    automation_level: Literal["shadow", "suggest", "assist", "auto"]
    kill_switch: bool
    version: int


def has_gold(value) -> bool:
    if isinstance(value, dict):
        return any(str(k).lower().startswith("gold") or has_gold(v) for k, v in value.items())
    return isinstance(value, list) and any(has_gold(v) for v in value)


def iso(at) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def hidden(case: dict, level: str) -> bool:
    """In shadow mode nobody sees the suggestion before deciding. `level` is the current setting."""
    in_shadow = case["level"] == "shadow" or (level == "shadow" and case["state"] != "closed")
    return in_shadow and case["human_decision"] is None


def summary(case: dict, level: str) -> dict:
    out = {k: case[k] for k in ("id", "external_id", "source", "state", "merchant", "item", "amount_usd", "rules_fired", "reason", "version")}
    out["suggested_decision"] = (case["suggestion"] or {}).get("decision")
    out["created_at"], out["updated_at"] = iso(case["created_at"]), iso(case["updated_at"])
    if hidden(case, level):
        out.update(suggested_decision=None, rules_fired=[], reason=None)
    return out


def event(row: dict, hide: bool) -> dict:
    data = row["data"]
    if hide:
        if row["type"] == "step_finished":
            data = {"step": data["step"], "output": {"hidden": True}}
        elif row["type"] == "escalated":
            data = {"rules_fired": [], "reason": None}
        elif row["type"] in ("failed", "refund_blocked"):
            data = {"reason": None}  # a model error can quote the model's answer
    return {"seq": row["seq"], "at": iso(row["at"]), "type": row["type"], "data": data}


def detail(case: dict, events: list[dict], level: str, order: dict | None = None) -> dict:
    hide = hidden(case, level)
    suggestion = case["suggestion"]
    if hide:
        suggestion = {"decision": None, "amount_usd": None, "rationale": None, "buyer_response_draft": None, "hidden": True}
    elif suggestion:
        suggestion = {**suggestion, "hidden": False}
    return {
        **summary(case, level),
        "record": case["record"],
        "suggestion": suggestion,
        "risk": case["risk"],
        "human_decision": case["human_decision"],
        "refund": case["refund"],
        "order": order,
        "events": [event(e, hide) for e in events],
        "agent_mode": case["agent_mode"],
    }
