from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(
    prefix="/status",
    tags=["Status Check"],
)


class StatusResponse(BaseModel):
    status: str


@router.get("", response_model=StatusResponse)
async def health_check() -> StatusResponse:
    return StatusResponse(status="ok")