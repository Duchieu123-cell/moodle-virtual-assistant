import asyncio
import os
import uuid

from fastapi import UploadFile

from src.core.exception import UnprocessableContentError


def resolve_pdf_mimetype(filename: str, raw_mimetype: str | None) -> str:
    """Chuẩn hóa MIME type cho file upload, xử lý các client gửi octet-stream/x-pdf cho file .pdf."""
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


def _write_bytes_sync(file_path: str, data: bytes) -> None:
    parent = os.path.dirname(file_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(file_path, "wb") as buffer:
        buffer.write(data)


async def write_bytes_async(file_path: str, data: bytes) -> None:
    """Ghi bytes xuống đĩa trên worker thread để không chặn FastAPI async event loop."""
    await asyncio.to_thread(_write_bytes_sync, file_path, data)


async def read_validated_pdf_bytes(
    file: UploadFile,
    *,
    max_bytes: int,
    error_type: str,
    empty_message: str,
    oversized_message: str,
) -> bytes:
    """Đọc toàn bộ bytes từ UploadFile và kiểm tra rỗng / vượt giới hạn dung lượng."""
    file_bytes = await file.read()
    if not file_bytes:
        raise UnprocessableContentError(message=empty_message, type=error_type)
    if len(file_bytes) > max_bytes:
        raise UnprocessableContentError(message=oversized_message, type=error_type)
    return file_bytes


def build_staging_path(staging_dir: str, safe_filename: str) -> str:
    """Tạo đường dẫn file tạm duy nhất trong thư mục staging."""
    return os.path.join(staging_dir, f"{uuid.uuid4()}_{safe_filename}")
