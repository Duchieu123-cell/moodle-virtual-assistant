import logging
import os

from fastapi import UploadFile

from src.core.exception import NotFoundError
from src.modules.file_processor.upload_utils import (
    build_staging_path,
    read_validated_pdf_bytes,
    resolve_pdf_mimetype,
    write_bytes_async,
)
from src.modules.file_upload.job_queue import (
    DEFAULT_DB_PATH,
    IngestionJobStore,
    IngestionWorker,
)
from src.modules.vector_database.vector_db import VectorDatabaseSingleton

logger = logging.getLogger(__name__)

STAGING_DIR = "files/file_vector_db"
MAX_INGEST_BYTES = 25 * 1024 * 1024  # 25MB


class FileUploadService:

    @staticmethod
    async def process_staged_file(temp_file_path: str, metadata: dict) -> bool:
        """Hàm xử lý thực tế được IngestionWorker gọi cho file đã lưu an toàn trên đĩa."""
        vector_db = VectorDatabaseSingleton.get()
        return await vector_db.add_file_to_index(temp_file_path, metadata)

    @staticmethod
    async def stage_and_enqueue(
        file: UploadFile,
        mimetype: str,
        fileurl: str,
        course_name: str,
        worker: IngestionWorker | None = None,
        staging_dir: str = STAGING_DIR,
    ) -> dict:
        """
        Lưu file upload xuống đĩa TRONG lúc request còn mở (tránh lỗi FastAPI đóng UploadFile
        trước khi background chạy), rồi đẩy job vào SQLite durable queue.
        """
        safe_filename = os.path.basename(file.filename or "") or "uploaded.pdf"
        resolved_mime = resolve_pdf_mimetype(
            safe_filename, mimetype or getattr(file, "content_type", None)
        )

        # Moodle observer có thể gửi cả .docx/.txt; trả về ignored gọn gàng vì hiện chỉ index PDF
        if resolved_mime != "application/pdf":
            logger.info(
                "Skipping unsupported file upload for ingestion: filename=%s, mimetype=%s",
                safe_filename,
                resolved_mime,
            )
            return {
                "status": "ignored",
                "message": f"Unsupported file type '{resolved_mime or 'unknown'}'. Currently only PDF files are indexed.",
                "job_id": None,
            }

        file_bytes = await read_validated_pdf_bytes(
            file,
            max_bytes=MAX_INGEST_BYTES,
            error_type="file_upload_error",
            empty_message="Uploaded PDF file is empty (0 bytes).",
            oversized_message="Uploaded PDF exceeds maximum allowed size (25MB).",
        )

        temp_file_path = build_staging_path(staging_dir, safe_filename)
        await write_bytes_async(temp_file_path, file_bytes)

        active_worker = worker or IngestionWorkerSingleton.get()
        job = active_worker.enqueue(
            temp_file_path=temp_file_path,
            filename=safe_filename,
            mimetype=resolved_mime,
            fileurl=fileurl,
            course_name=course_name,
        )
        logger.info(
            "Queued file ingestion job %s: filename=%s, bytes=%d, course=%s",
            job["job_id"],
            safe_filename,
            len(file_bytes),
            course_name,
        )
        return {
            "status": "success",
            "message": "File received and queued for background processing",
            "job_id": job["job_id"],
        }

    @staticmethod
    def get_job(job_id: str) -> dict:
        job = IngestionWorkerSingleton.get().store.get_job(job_id)
        if job is None:
            raise NotFoundError(
                message=f"Ingestion job '{job_id}' not found",
                type="ingest_job_not_found",
            )
        return job

    @staticmethod
    def list_jobs(limit: int = 20, status: str | None = None) -> dict:
        jobs = IngestionWorkerSingleton.get().store.list_jobs(limit=limit, status=status)
        return {"jobs": jobs, "count": len(jobs)}


class IngestionWorkerSingleton:
    _instance: IngestionWorker | None = None

    @staticmethod
    def get() -> IngestionWorker:
        if IngestionWorkerSingleton._instance is None:
            store = IngestionJobStore(db_path=DEFAULT_DB_PATH)
            IngestionWorkerSingleton._instance = IngestionWorker(
                store=store,
                processor_fn=FileUploadService.process_staged_file,
            )
        return IngestionWorkerSingleton._instance