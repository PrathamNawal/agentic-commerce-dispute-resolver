import csv
import io
import json
from pathlib import Path

import httpx
import pytest

from rehearsal import import_sheet, reviewer_pack

DISPUTES = json.loads((Path(__file__).parents[2] / "data/disputes.json").read_text())


def test_pack_is_blind_and_dev_only(tmp_path):
    paths = reviewer_pack.make_pack(DISPUTES, ["asha", "ben"], tmp_path)
    dev = {d["id"] for d in DISPUTES if d["split"] == "dev"}
    refs = []
    for path in paths:
        rows = list(csv.DictReader(path.open()))
        refs.append([r["case_ref"] for r in rows])
        assert len(rows) == 20 and set(refs[-1]) <= dev
        assert list(rows[0]) == reviewer_pack.SHOWN + reviewer_pack.ANSWERS
    assert set(refs[0]) == set(refs[1]) and refs[0] != refs[1]
    text = "".join(p.read_text() for p in paths)
    for dispute in DISPUTES:
        for key in ("gold_rationale", "dispute_reason"):
            if dispute["split"] == "heldout" or key == "gold_rationale":
                assert dispute[key] not in text
    assert "buyer_remorse" not in (tmp_path / "instructions.md").read_text()  # headings are plain words
    with pytest.raises(SystemExit, match="not overwritten"):
        reviewer_pack.make_pack(DISPUTES, ["asha", "ben"], tmp_path)
    with pytest.raises(SystemExit):
        reviewer_pack.make_pack(DISPUTES, ["solo"], tmp_path)


SHEET = """case_ref,amount_usd,decision,amount_usd_refunded,note
D-001,89.99,Refund,$10,half back
D-002,89.99,,,
"""


def test_read_sheet_and_reject_bad_rows():
    decisions, errors = import_sheet.read_sheet(io.StringIO(SHEET), "asha")
    assert errors == []
    assert decisions == [{"case_ref": "D-001", "reviewer": "asha", "action": "edit", "decision": "refund",
                          "note": "half back", "amount_usd": 10.0}]
    bad = SHEET + "D-003,50,refund,60,x\nD-004,50,maybe,,x\nD-005,50,deny,,\nD-001,89.99,deny,,x\nD-006,50,refund,nan,x\nD-007,50,refund,0,x\n"
    _, errors = import_sheet.read_sheet(io.StringIO(bad), "asha")
    assert [e.split()[1] for e in errors] == ["4", "5", "6", "7", "8", "9"]


def test_post_uses_current_version_and_reports_conflicts():
    sent = []

    def api(request):
        if request.url.path == "/v1/cases":
            return httpx.Response(200, json={"items": [{"id": "c1", "external_id": "D-001"},
                                                       {"id": "c2", "external_id": "D-002"}], "next_cursor": None})
        if request.method == "GET":
            return httpx.Response(200, json={"version": 3})
        sent.append(json.loads(request.content))
        return httpx.Response(409 if "c2" in request.url.path else 200, json={})

    entry = {"reviewer": "a", "action": "edit", "decision": "deny", "note": "n"}
    http = httpx.Client(transport=httpx.MockTransport(api), base_url="http://fake")
    posted, errors = import_sheet.post_decisions(http, [{"case_ref": r, **entry} for r in ("D-001", "D-002", "D-009")])
    assert posted == 1 and len(errors) == 2
    assert sent[0] == {"action": "edit", "decision": "deny", "note": "n", "version": 3}


def test_a_case_ref_held_by_two_cases_is_not_guessed():
    sent = []

    def api(request):
        if request.method == "POST":
            sent.append(request.url.path)
        return httpx.Response(200, json={"items": [{"id": "new", "external_id": "D-001"},
                                                   {"id": "old", "external_id": "D-001"}], "next_cursor": None})

    http = httpx.Client(transport=httpx.MockTransport(api), base_url="http://fake")
    posted, errors = import_sheet.post_decisions(http, [{"case_ref": "D-001", "action": "edit"}])
    assert (posted, sent) == (0, []) and "2 cases" in errors[0]
