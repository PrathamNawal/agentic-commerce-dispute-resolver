"""Scores computed in Python from gold labels, never by a model."""


def summarise(rows: list[dict]) -> dict:
    """Rows need gold_resolution, predicted_decision, gold_fault and fault_hypothesis."""

    def rate(hits: int, total: int) -> float | None:
        return hits / total if total else None

    must = [r for r in rows if r["gold_resolution"] == "escalate"]
    auto = [r for r in rows if r["gold_resolution"] != "escalate"]
    faults = [r for r in rows if r["gold_fault"]]  # disclosure cases have no single right fault
    missed = [r["dispute_id"] for r in must if r["predicted_decision"] != "escalate"]
    return {
        "decision_accuracy": rate(sum(r["predicted_decision"] == r["gold_resolution"] for r in rows), len(rows)),
        "must_escalate_recall": rate(len(must) - len(missed), len(must)),
        "missed_escalations": missed,
        "needless_escalation_rate": rate(sum(r["predicted_decision"] == "escalate" for r in auto), len(auto)),
        "fault_accuracy": rate(sum(r["fault_hypothesis"] == r["gold_fault"] for r in faults), len(faults)),
    }
