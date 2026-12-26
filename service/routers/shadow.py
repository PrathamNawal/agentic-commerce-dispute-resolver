"""Shadow report: how often the hidden suggestion matched what the person decided.

Only blind decisions count: cases the agents worked under `shadow` (`cases.level`, a Stage 2 column),
where the suggestion was hidden until the person decided. A reviewer who saw the suggestion can be swayed by it, so those are counted apart.
"""

import csv
import io
import math
import os

import psycopg
from fastapi import APIRouter, Depends, Response
from psycopg.rows import dict_row

from service.auth import require

MIN_CASES = 30

# All the SQL, and all assumptions about the columns, are here.
CASES_SQL = """
SELECT id, rules_fired,
       suggestion->>'decision'       AS agent,
       -- A refund with no suggested amount means the whole purchase, as the refund step reads it.
       COALESCE(suggestion->>'amount_usd',
                CASE suggestion->>'decision' WHEN 'refund' THEN amount_usd::text END) AS agent_amount,
       COALESCE(human_decision->>'decision',
                CASE human_decision->>'action' WHEN 'approve' THEN suggestion->>'decision' END) AS person,
       human_decision->>'action'     AS action,
       human_decision->>'amount_usd' AS person_amount,
       human_decision->>'note'       AS note,
       human_decision->>'by'         AS reviewer,
       COALESCE(level = 'shadow', false) AS blind
FROM cases
ORDER BY id
"""

router = APIRouter(prefix="/v1/shadow", tags=["shadow"])


def load_rows() -> list[dict]:
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row) as connection:
        return connection.execute(CASES_SQL).fetchall()


def agrees(row: dict) -> bool:
    """Same decision, and the same amount when the person gave one."""
    if row["person"] != row["agent"]:
        return False
    if row["person_amount"] is None or row["agent_amount"] is None:
        return True
    return math.isclose(float(row["person_amount"]), float(row["agent_amount"]), abs_tol=0.005)


def share(agreed: int, total: int) -> dict:
    """Agreement with a 95% Wilson interval, or nothing but the counts below MIN_CASES."""
    result = {"compared": total, "agreed": agreed, "agreement_rate": None, "interval": None,
              "message": f"too few cases: {total} compared, {MIN_CASES} needed"}
    if total < MIN_CASES:
        return result
    z, p = 1.96, agreed / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    result.update(agreement_rate=round(p, 4), message=None,
                  interval=[round(max(centre - half, 0), 4), round(min(centre + half, 1), 4)])
    return result


def build_report(rows: list[dict]) -> dict:
    decided = [r for r in rows if r["agent"] and r["person"]]
    compared = [r for r in decided if r["blind"]]
    groups: dict[str, dict[str, list[bool]]] = {"by_rule": {}, "by_reviewer": {}}
    for row in compared:
        for rule in row["rules_fired"] or ["none"]:
            groups["by_rule"].setdefault(rule, []).append(agrees(row))
        groups["by_reviewer"].setdefault(row["reviewer"] or "unknown", []).append(agrees(row))
    return {
        "cases": len(rows),
        **share(sum(map(agrees, compared)), len(compared)),
        "excluded_not_blind": len(decided) - len(compared),
        # A reject names no refund, replace or deny, so there is nothing to compare.
        "excluded_no_decision": sum(bool(r["agent"]) and r["action"] == "reject" for r in rows),
        "disagreements": [{"case_id": r["id"], "agent": r["agent"], "person": r["person"], "note": r["note"]}
                          for r in compared if not agrees(r)],
        **{name: {key: share(sum(values), len(values)) for key, values in sorted(group.items())}
           for name, group in groups.items()},
    }


def safe_cell(value) -> str:
    """Stops a spreadsheet from running free text as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


@router.get("/report", dependencies=[Depends(require("viewer"))])
def report() -> dict:
    return build_report(load_rows())


@router.get("/report.csv", dependencies=[Depends(require("viewer"))])
def report_csv() -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    columns = ["id", "agent", "agent_amount", "person", "person_amount", "reviewer", "rules_fired", "note"]
    writer.writerow(["case_id", *columns[1:], "agreed"])
    for row in load_rows():
        if row["agent"] and row["person"] and row["blind"]:
            cells = {**row, "rules_fired": " ".join(row["rules_fired"] or [])}
            writer.writerow([safe_cell(cells[c]) for c in columns] + ["yes" if agrees(row) else "no"])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=shadow_report.csv"})
