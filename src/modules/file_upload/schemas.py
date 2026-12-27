from typing import Any

from pydantic import BaseModel, Field


class IngestFileResponse(BaseModel):
    status: str
    message: str
    job_id: str | None = None


class IngestJobListResponse(BaseModel):
    jobs: list[dict[str, Any]] = Field(default_factory=list)
    count: int
