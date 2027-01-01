"""Reads synthetic dispute/transaction records. Stands in for a real ACP transaction-log API."""

import json
import os
from pathlib import Path

# DISPUTES_PATH points an eval at another labelled set, such as data/disputes_v2.json.
DATA_PATH = Path(os.getenv("DISPUTES_PATH") or Path(__file__).resolve().parent.parent.parent / "data" / "disputes.json")


def lookup_dispute(dispute_id: str) -> dict:
    """Look up a dispute's transaction details and the purchasing agent's action log by dispute ID."""
    disputes = json.loads(DATA_PATH.read_text())
    for d in disputes:
        if d["id"] == dispute_id:
            return {
                "id": d["id"],
                "buyer_agent": d["buyer_agent"],
                "merchant": d["merchant"],
                "transaction": d["transaction"],
                "agent_action_log": d["agent_action_log"],
                "dispute_reason": d["dispute_reason"],
            }
    return {"error": f"no dispute found with id {dispute_id}"}


def load_all_disputes(split: str | None = None) -> list[dict]:
    """All disputes, or one split: "dev" (safe to tune prompts on) or "heldout" (score only)."""
    disputes = json.loads(DATA_PATH.read_text())
    return [d for d in disputes if split is None or d["split"] == split]


def lookup_dispute_with_gold(dispute_id: str) -> dict:
    """Full record including gold_resolution/gold_rationale — for the Reviewer Agent and eval
    harness only. Never pass this to Intake/Policy/Resolution; they must not see the answer."""
    for d in load_all_disputes():
        if d["id"] == dispute_id:
            return d
    return {"error": f"no dispute found with id {dispute_id}"}
