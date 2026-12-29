from fastapi import APIRouter, Request

from service import migrate
from service.models import ApiError

router = APIRouter()


@router.get("/healthz")
def healthz():
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request):
    try:
        with request.app.state.pool.connection(timeout=2) as conn:
            if migrate.is_migrated(conn):
                return {"status": "ready"}
    except Exception:
        pass
    raise ApiError(503, "not_ready", "The database is unreachable or not migrated.")
