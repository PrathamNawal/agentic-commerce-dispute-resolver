"""Tiny stand-in for the contract API, in memory. For testing operations code only.

STANDIN_BAD=ready|smoke|worker breaks one thing, to test rollback.
"""

import asyncio
import json
import os

import jwt
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse

app = FastAPI()
SECRET = os.getenv("AUTH_JWT_SECRET", "standin-secret-for-local-tests-only")
BAD = os.getenv("STANDIN_BAD", "")
cases: dict[str, dict] = {}


def user(authorization: str) -> dict:
    try:
        return jwt.decode(authorization.removeprefix("Bearer "), SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401) from None


def find(case_id: str) -> dict:
    if case_id not in cases:
        raise HTTPException(404)
    return cases[case_id]


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz():
    if BAD == "ready":
        raise HTTPException(503)
    return {"ok": True}


@app.post("/auth/dev-login")
def dev_login(body: dict):
    if os.getenv("DEV_LOGIN") != "1":
        raise HTTPException(404)
    return {"token": jwt.encode({"sub": body["name"], **body}, SECRET, algorithm="HS256")}


@app.post("/v1/cases", status_code=201)
def create(body: dict, authorization: str = Header("")):
    user(authorization)
    case_id = f"c_{len(cases) + 1}"
    cases[case_id] = {"id": case_id, "state": "awaiting_review", "version": 1, **body}
    return cases[case_id]


@app.get("/v1/cases")
def listing(authorization: str = Header(""), limit: int = 20):
    user(authorization)
    if BAD == "smoke":
        raise HTTPException(500)
    return {"items": list(cases.values())[-limit:], "next_cursor": None}


@app.get("/v1/cases/{case_id}")
def read(case_id: str, authorization: str = Header("")):
    user(authorization)
    return find(case_id)


@app.get("/v1/cases/{case_id}/events")
async def events(case_id: str, authorization: str = Header("")):
    user(authorization)
    find(case_id)

    async def stream():
        for seq, kind in enumerate(("queued", "step_started", "step_finished"), 1):
            yield f"data: {json.dumps({'seq': seq, 'type': kind, 'data': {}})}\n\n"
            await asyncio.sleep(0.02)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/v1/cases/{case_id}/decision")
def decide(case_id: str, body: dict, authorization: str = Header("")):
    user(authorization)
    case = find(case_id)
    if case["state"] != "awaiting_review" or body.get("version") != case["version"]:
        raise HTTPException(409)
    case.update(state="approved" if body["action"] == "approve" else "rejected", version=case["version"] + 1)
    return case
