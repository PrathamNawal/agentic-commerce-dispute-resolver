from fastapi import APIRouter, Depends

from service import telemetry
from service.auth import require

router = APIRouter(prefix="/v1/metrics")


@router.get("")
def read(user: dict = Depends(require("viewer"))):
    return telemetry.metrics_summary()
