import logging
import os
import uuid
from fastapi import UploadFile

from src.core.exception import UnprocessableContentError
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
    def _resolve_mimetype(filename: str, raw_mimetype: str | None) -> str:
        raw = (raw_mimetype or "").split(";", 1)[0].strip().lower()
        if raw == "application/pdf":
            return "application/pdf"
        if filename.lower().endswith(".pdf") and raw in (
            "",
            "application/octet-stream",
            "application/x-pdf",
        ):
            return "application/pdf"
        return raw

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
        resolved_mime = FileUploadService._resolve_mimetype(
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

        file_bytes = await file.read()
        if not file_bytes:
            raise UnprocessableContentError(
                message="Uploaded PDF file is empty (0 bytes).",
                type="file_upload_error",
            )
        if len(file_bytes) > MAX_INGEST_BYTES:
            raise UnprocessableContentError(
                message="Uploaded PDF exceeds maximum allowed size (25MB).",
                type="file_upload_error",
            )

        os.makedirs(staging_dir, exist_ok=True)
        temp_file_path = os.path.join(staging_dir, f"{uuid.uuid4()}_{safe_filename}")
        with open(temp_file_path, "wb") as buffer:
            buffer.write(file_bytes)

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