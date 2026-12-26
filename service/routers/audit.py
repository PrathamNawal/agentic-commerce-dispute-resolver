from fastapi import APIRouter, Depends, Request
from fastapi.encoders import jsonable_encoder

from service.auth import require

router = APIRouter(prefix="/v1/audit")


@router.get("")
def read(request: Request, case_id: str | None = None, user: dict = Depends(require("viewer"))):
    from service import audit

    with request.app.state.pool.connection() as conn:
        return jsonable_encoder({"items": audit.entries(conn, case_id), "chain_ok": audit.verify(conn)})
