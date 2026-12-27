import asyncio
import logging
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "files/ingest_jobs.db"


class IngestionJobStore:
    """
    SQLite-backed durable queue lưu trạng thái các job ingest file tài liệu.
    Hỗ trợ WAL mode, recovery khi restart container, dedup theo doc_key và retry backoff.
    """

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingest_jobs (
                    job_id TEXT PRIMARY KEY,
                    doc_key TEXT NOT NULL,
                    temp_file_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    mimetype TEXT NOT NULL,
                    fileurl TEXT NOT NULL,
                    course_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    next_run_at REAL NOT NULL,
                    error_message TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ingest_jobs_status_next
                ON ingest_jobs (status, next_run_at)
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ingest_jobs_doc_key
                ON ingest_jobs (doc_key, status)
                """
            )
            self._conn.commit()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        return dict(row)

    @staticmethod
    def remove_staging_file(path: str) -> None:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                logger.warning("Failed to remove staging file %s: %s", path, e)

    def enqueue(
        self,
        *,
        temp_file_path: str,
        filename: str,
        mimetype: str,
        fileurl: str,
        course_name: str,
        max_attempts: int = 3,
    ) -> dict:
        now = time.time()
        job_id = str(uuid.uuid4())
        doc_key = f"{course_name}::{filename}::{fileurl}"
        stale_paths: list[str] = []

        with self._lock:
            # Nếu đã có job cùng doc_key đang nằm chờ queued -> đánh dấu superseded để tránh xử lý bản cũ
            rows = self._conn.execute(
                "SELECT job_id, temp_file_path FROM ingest_jobs WHERE doc_key = ? AND status = 'queued'",
                (doc_key,),
            ).fetchall()
            for r in rows:
                stale_paths.append(r["temp_file_path"])
            if rows:
                self._conn.execute(
                    """
                    UPDATE ingest_jobs
                    SET status = 'superseded',
                        error_message = 'Replaced by newer upload',
                        updated_at = ?
                    WHERE doc_key = ? AND status = 'queued'
                    """,
                    (now, doc_key),
                )

            self._conn.execute(
                """
                INSERT INTO ingest_jobs (
                    job_id, doc_key, temp_file_path, filename, mimetype, fileurl, course_name,
                    status, attempts, max_attempts, next_run_at, error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?, NULL, ?, ?)
                """,
                (
                    job_id,
                    doc_key,
                    temp_file_path,
                    filename,
                    mimetype,
                    fileurl,
                    course_name,
                    max_attempts,
                    now,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            created = self._conn.execute(
                "SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()

        for path in stale_paths:
            if path != temp_file_path:
                self.remove_staging_file(path)

        return self._row_to_dict(created) or {}

    def recover_interrupted_jobs(self) -> int:
        """Khôi phục các job đang processing trước khi server/container tắt đột ngột."""
        now = time.time()
        recovered = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT job_id, temp_file_path FROM ingest_jobs WHERE status = 'processing'"
            ).fetchall()
            for row in rows:
                if row["temp_file_path"] and os.path.exists(row["temp_file_path"]):
                    self._conn.execute(
                        """
                        UPDATE ingest_jobs
                        SET status = 'queued',
                            next_run_at = ?,
                            error_message = 'Recovered after server restart',
                            updated_at = ?
                        WHERE job_id = ?
                        """,
                        (now, now, row["job_id"]),
                    )
                    recovered += 1
                else:
                    self._conn.execute(
                        """
                        UPDATE ingest_jobs
                        SET status = 'failed',
                            error_message = 'Staging file missing after server restart',
                            updated_at = ?
                        WHERE job_id = ?
                        """,
                        (now, row["job_id"]),
                    )
            self._conn.commit()
        return recovered

    def claim_next_ready_job(self, now: float | None = None) -> dict | None:
        ts = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM ingest_jobs j
                WHERE j.status = 'queued'
                  AND j.next_run_at <= ?
                  AND NOT EXISTS (
                      SELECT 1 FROM ingest_jobs p
                      WHERE p.doc_key = j.doc_key AND p.status = 'processing'
                  )
                ORDER BY j.created_at ASC
                LIMIT 1
                """,
                (ts,),
            ).fetchone()
            if row is None:
                return None

            self._conn.execute(
                """
                UPDATE ingest_jobs
                SET status = 'processing',
                    attempts = attempts + 1,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (ts, row["job_id"]),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM ingest_jobs WHERE job_id = ?", (row["job_id"],)
            ).fetchone()
            return self._row_to_dict(updated)

    def mark_completed(self, job_id: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE ingest_jobs
                SET status = 'completed',
                    error_message = NULL,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (now, job_id),
            )
            self._conn.commit()

    def mark_retry_or_failed(
        self,
        job_id: str,
        error_message: str,
        backoff_base_seconds: float = 5.0,
    ) -> tuple[str, bool]:
        """
        Đưa job trở lại 'queued' nếu còn lượt retry, ngược lại đánh dấu 'failed'.
        Trả về (new_status, should_cleanup_staging_file).
        """
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT attempts, max_attempts FROM ingest_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return "failed", True

            attempts = int(row["attempts"])
            max_attempts = int(row["max_attempts"])
            if attempts < max_attempts:
                delay = backoff_base_seconds * (2 ** max(0, attempts - 1))
                self._conn.execute(
                    """
                    UPDATE ingest_jobs
                    SET status = 'queued',
                        next_run_at = ?,
                        error_message = ?,
                        updated_at = ?
                    WHERE job_id = ?
                    """,
                    (now + delay, error_message[:500], now, job_id),
                )
                self._conn.commit()
                return "queued", False

            self._conn.execute(
                """
                UPDATE ingest_jobs
                SET status = 'failed',
                    error_message = ?,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (error_message[:500], now, job_id),
            )
            self._conn.commit()
            return "failed", True

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            return self._row_to_dict(row)

    def list_jobs(self, limit: int = 20, status: str | None = None) -> list[dict]:
        safe_limit = max(1, min(100, int(limit)))
        with self._lock:
            if status:
                rows = self._conn.execute(
                    """
                    SELECT * FROM ingest_jobs
                    WHERE status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM ingest_jobs
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception as e:
                logger.warning("Error closing IngestionJobStore: %s", e)


class IngestionWorker:
    """
    Bounded async worker xử lý tuần tự các job từ IngestionJobStore trong FastAPI lifespan.
    Tránh quá tải RAM/CPU và rate-limit khi nhiều file được upload cùng lúc.
    """

    def __init__(
        self,
        store: IngestionJobStore,
        processor_fn: Callable[[str, dict], Awaitable[bool]],
        poll_interval: float = 1.0,
        backoff_base_seconds: float = 5.0,
    ):
        self.store = store
        self.processor_fn = processor_fn
        self.poll_interval = poll_interval
        self.backoff_base_seconds = backoff_base_seconds
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None

    def enqueue(
        self,
        *,
        temp_file_path: str,
        filename: str,
        mimetype: str,
        fileurl: str,
        course_name: str,
        max_attempts: int = 3,
    ) -> dict:
        job = self.store.enqueue(
            temp_file_path=temp_file_path,
            filename=filename,
            mimetype=mimetype,
            fileurl=fileurl,
            course_name=course_name,
            max_attempts=max_attempts,
        )
        if self._wake_event is not None:
            self._wake_event.set()
        return job

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        recovered = self.store.recover_interrupted_jobs()
        if recovered:
            logger.info("Recovered %d interrupted file ingestion job(s) on startup.", recovered)
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop(), name="file-ingestion-worker")
        logger.info("File ingestion worker started (db=%s).", self.store.db_path)

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wake_event is not None:
            self._wake_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=10.0)
            except TimeoutError:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            except asyncio.CancelledError:
                pass
            self._task = None
        self.store.close()
        logger.info("File ingestion worker stopped.")

    async def process_one_ready_job(self) -> bool:
        """Xử lý tối đa 1 job sẵn sàng. Trả về True nếu có job được xử lý."""
        job = self.store.claim_next_ready_job()
        if job is None:
            return False

        job_id = job["job_id"]
        temp_file_path = job["temp_file_path"]
        metadata = {
            "filename": job["filename"],
            "mimetype": job["mimetype"],
            "fileurl": job["fileurl"],
            "course_name": job["course_name"],
        }

        if not os.path.exists(temp_file_path):
            logger.error("Staging file missing for job %s: %s", job_id, temp_file_path)
            self.store.mark_retry_or_failed(
                job_id,
                "Staging file not found on disk",
                backoff_base_seconds=0.0,
            )
            return True

        logger.info(
            "Start ingestion job %s (attempt %d/%d): filename=%s, course=%s",
            job_id,
            job["attempts"],
            job["max_attempts"],
            job["filename"],
            job["course_name"],
        )

        try:
            ok = await self.processor_fn(temp_file_path, metadata)
            if ok:
                self.store.mark_completed(job_id)
                self.store.remove_staging_file(temp_file_path)
                logger.info("Ingestion job %s completed successfully.", job_id)
            else:
                new_status, cleanup = self.store.mark_retry_or_failed(
                    job_id,
                    "VectorDatabase.add_file_to_index returned False",
                    backoff_base_seconds=self.backoff_base_seconds,
                )
                logger.warning(
                    "Ingestion job %s returned False -> status=%s", job_id, new_status
                )
                if cleanup:
                    self.store.remove_staging_file(temp_file_path)
        except asyncio.CancelledError:
            # Nếu shutdown giữa chừng, trả lại queued để lần khởi động sau tiếp tục xử lý
            self.store.recover_interrupted_jobs()
            raise
        except Exception as e:
            logger.exception("Ingestion job %s raised exception: %s", job_id, e)
            new_status, cleanup = self.store.mark_retry_or_failed(
                job_id,
                str(e),
                backoff_base_seconds=self.backoff_base_seconds,
            )
            logger.warning("Ingestion job %s transitioned to %s", job_id, new_status)
            if cleanup:
                self.store.remove_staging_file(temp_file_path)

        return True

    async def _run_loop(self) -> None:
        assert self._stop_event is not None and self._wake_event is not None
        while not self._stop_event.is_set():
            processed = await self.process_one_ready_job()
            if processed:
                continue

            self._wake_event.clear()
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                continue
