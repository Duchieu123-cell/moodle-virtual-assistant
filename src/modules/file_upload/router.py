from fastapi import APIRouter, File, Form, Query, UploadFile, status

from src.core.exception import NotFoundError
from src.modules.file_upload.service import FileUploadService, IngestionWorkerSingleton

router = APIRouter(
    tags=["File Upload"]
)


@router.post("/ingest/file", status_code=status.HTTP_202_ACCEPTED)
async def file_upload(
    file: UploadFile = File(...),
    mimetype: str = Form(...),
    fileurl: str = Form(...),
    course_name: str = Form(""),
):
    # Lưu file xuống đĩa trong request rồi đưa vào hàng đợi bền vững SQLite (trả về ngay cho Moodle)
    return await FileUploadService.stage_and_enqueue(
        file=file,
        mimetype=mimetype,
        fileurl=fileurl,
        course_name=course_name,
    )


@router.get("/ingest/jobs/{job_id}")
async def get_ingest_job_status(job_id: str):
    job = IngestionWorkerSingleton.get().store.get_job(job_id)
    if job is None:
        raise NotFoundError(
            message=f"Ingestion job '{job_id}' not found",
            type="ingest_job_not_found",
        )
    return job


@router.get("/ingest/jobs")
async def list_ingest_jobs(
    limit: int = Query(20, ge=1, le=100),
    job_status: str | None = Query(None, alias="status"),
):
    jobs = IngestionWorkerSingleton.get().store.list_jobs(limit=limit, status=job_status)
    return {"jobs": jobs, "count": len(jobs)}