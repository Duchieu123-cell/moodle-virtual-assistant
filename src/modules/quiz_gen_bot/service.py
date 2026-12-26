from src.modules.quiz_gen_bot.prompt import (
    BLOOM_TAXONOMY,
    PROMPT_WITH_CONTENT,
    PROMPT_WITHOUT_CONTENT,
)
from src.modules.quiz_gen_bot.schemas import GeneratedQuiz, Question
from src.modules.file_processor.service import FileProcessService
from src.core.exception import (
    AppException,
    UnprocessableContentError,
    InternalServerError,
)
from src.core.config import settings
from langchain_groq import ChatGroq
import asyncio
import os
import uuid
import logging
from fastapi import UploadFile

GROQ_API_KEY = settings.GROQ_API_KEY
LLM_MODEL_NAME = "openai/gpt-oss-120b"
MAX_CONTEXT_CHARS = 45000
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
logger = logging.getLogger(__name__)


class QuizGenService:

    @staticmethod
    def _build_structured_chain(prompt_template, method: str, strict: bool | None):
        llm = ChatGroq(
            model_name=LLM_MODEL_NAME,
            temperature=0.7,
            groq_api_key=GROQ_API_KEY,
        ).with_structured_output(
            GeneratedQuiz,
            method=method,
            strict=strict,
            include_raw=True,
        )
        return prompt_template | llm

    @staticmethod
    def _normalize_questions(questions: list[Question], level_info: dict, limit: int) -> list[Question]:
        expected_level = level_info["level"]
        expected_keyword = expected_level.split()[0].lower()
        normalized: list[Question] = []
        for q in questions[:limit]:
            if expected_keyword not in (q.cognitive_level or "").lower():
                q.cognitive_level = expected_level
            normalized.append(q)
        return normalized

    @staticmethod
    async def _generate_for_level(
        context: str | None, request: str, num_questions: int, level_key: str
    ) -> tuple[list[Question], Exception | None]:
        """
        Hàm private xử lý việc tạo câu hỏi cho một mức độ cụ thể.
        Giúp LLM tập trung hoàn toàn vào một logic duy nhất (Nhớ/Hiểu/Vận dụng).
        """
        if num_questions <= 0:
            return [], None

        level_info = BLOOM_TAXONOMY[level_key]
        has_context = bool(context and context.strip())
        prompt_template = PROMPT_WITH_CONTENT if has_context else PROMPT_WITHOUT_CONTENT
        payload = {
            "request": request,
            "num_questions": num_questions,
            "cognitive_level": level_info["level"],
            "level_instruction": level_info["instruction"],
        }
        if has_context:
            payload["document_content"] = context

        methods_to_try: list[tuple[str, bool | None]] = [
            ("json_schema", True),
            ("json_mode", None),
        ]
        last_error: Exception | None = None

        for method, strict in methods_to_try:
            try:
                chain = QuizGenService._build_structured_chain(
                    prompt_template, method=method, strict=strict
                )
                result = await chain.ainvoke(payload)

                if isinstance(result, GeneratedQuiz):
                    parsed = result
                    parsing_error = None
                    raw_msg = None
                elif isinstance(result, dict):
                    parsed = result.get("parsed")
                    parsing_error = result.get("parsing_error")
                    raw_msg = result.get("raw")
                else:
                    parsed = None
                    parsing_error = None
                    raw_msg = None

                if parsed and parsed.questions:
                    return (
                        QuizGenService._normalize_questions(
                            parsed.questions, level_info, num_questions
                        ),
                        None,
                    )

                raw_preview = str(getattr(raw_msg, "content", raw_msg or ""))[:300]
                logger.warning(
                    "Quiz LLM returned empty/unparsed response (level=%s, method=%s, has_context=%s, parsing_error=%s, raw=%r)",
                    level_key,
                    method,
                    has_context,
                    parsing_error,
                    raw_preview,
                )
                last_error = parsing_error if isinstance(parsing_error, Exception) else ValueError(
                    f"Empty questions for level '{level_key}' using method '{method}'"
                )
            except Exception as e:
                last_error = e
                logger.warning(
                    "Quiz generation attempt failed (level=%s, method=%s): %s",
                    level_key,
                    method,
                    e,
                )

        if last_error is not None:
            logger.error(
                "All attempts failed for level %s (%d requested): %s",
                level_key,
                num_questions,
                last_error,
            )
        return [], last_error

    @staticmethod
    def _resolve_upload_mimetype(filename: str, raw_content_type: str | None) -> str:
        raw_mime = (raw_content_type or "").split(";", 1)[0].strip().lower()
        if raw_mime == "application/pdf":
            return "application/pdf"
        if filename.lower().endswith(".pdf") and raw_mime in (
            "",
            "application/octet-stream",
            "application/x-pdf",
        ):
            return "application/pdf"
        return raw_mime

    @staticmethod
    async def _extract_file_context(file: UploadFile) -> str:
        """Lưu tạm file upload, trích xuất văn bản qua FileProcessService và luôn dọn file tạm."""
        safe_filename = os.path.basename(file.filename or "") or "uploaded.pdf"
        resolved_mime = QuizGenService._resolve_upload_mimetype(
            safe_filename, getattr(file, "content_type", None)
        )
        if resolved_mime != "application/pdf":
            raise UnprocessableContentError(
                message="Định dạng tài liệu không được hỗ trợ. Vui lòng tải lên file .pdf.",
                type="quiz_generate_error",
            )

        file_bytes = await file.read()
        if not file_bytes:
            raise UnprocessableContentError(
                message="File PDF tải lên bị rỗng (0 bytes).",
                type="quiz_generate_error",
            )
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise UnprocessableContentError(
                message="Kích thước file PDF vượt quá giới hạn 10MB.",
                type="quiz_generate_error",
            )

        temp_dir = "files/file_quiz_gen"
        os.makedirs(temp_dir, exist_ok=True)
        temp_file_path = os.path.join(temp_dir, f"{uuid.uuid4()}_{safe_filename}")

        try:
            with open(temp_file_path, "wb") as buffer:
                buffer.write(file_bytes)

            logger.info(
                "Processing uploaded quiz file: filename=%s, bytes=%d, mimetype=%s",
                safe_filename,
                len(file_bytes),
                resolved_mime,
            )
            metadata: dict[str, str] = {
                "filename": safe_filename,
                "mimetype": resolved_mime,
            }
            docs = await FileProcessService.process_file(temp_file_path, metadata)
        finally:
            if os.path.exists(temp_file_path):
                os.remove(temp_file_path)

        valid_docs = [doc for doc in (docs or []) if (doc.page_content or "").strip()]
        if not valid_docs:
            raise UnprocessableContentError(
                message="Uploaded file does not contain any valid text content to generate a quiz.",
                type="quiz_generate_error",
            )

        context_parts: list[str] = []
        total_chars = 0
        for idx, doc in enumerate(valid_docs, start=1):
            page_info = doc.metadata.get("page", "Unknown Page")
            chunk = f"--- Section {idx} ---\n{doc.page_content}"
            sep_len = 2 if context_parts else 0
            if total_chars + sep_len + len(chunk) > MAX_CONTEXT_CHARS:
                if not context_parts:
                    context_parts.append(chunk[:MAX_CONTEXT_CHARS])
                    total_chars = len(context_parts[0])
                logger.warning(
                    "Truncating quiz document context at %d chars (page %s) to fit LLM limit",
                    total_chars,
                    page_info,
                )
                break
            context_parts.append(chunk)
            total_chars += sep_len + len(chunk)

        return "\n\n".join(context_parts)
    
    @staticmethod
    async def quiz_generate(
        context: str | None, request: str, num_easy: int, num_medium: int, num_hard: int
    ) -> dict:
        """
        Hàm chính tạo quiz: Sử dụng thuật toán chạy song song (Async)
        để tổng hợp các câu hỏi từ 3 mức độ nhận thức khác nhau.
        """
        level_specs = [
            ("easy", num_easy),
            ("medium", num_medium),
            ("hard", num_hard),
        ]
        tasks = [
            QuizGenService._generate_for_level(context, request, count, level_key)
            for level_key, count in level_specs
        ]

        results = await asyncio.gather(*tasks)

        all_questions: list[Question] = []
        active_errors: list[Exception] = []
        active_levels = sum(1 for _, count in level_specs if count > 0)

        for (level_key, count), (q_list, err) in zip(level_specs, results):
            logger.info("Generated %d/%d questions for level '%s'", len(q_list), count, level_key)
            all_questions.extend(q_list)
            if count > 0 and err is not None:
                active_errors.append(err)

        logger.info("Generated %d questions total", len(all_questions))

        # Nếu có câu hỏi yêu cầu nhưng tất cả đều thất bại do lỗi LLM/API ngoài ý muốn
        if not all_questions and active_levels > 0 and len(active_errors) == active_levels:
            if not all(isinstance(err, ValueError) for err in active_errors):
                raise InternalServerError(
                    message="Failed to generate quiz from LLM provider",
                    type="quiz_generate_error",
                )

        final_quiz = GeneratedQuiz(questions=all_questions)
        return final_quiz.model_dump()

    @staticmethod
    async def quiz_generate_process(
        prompt: str,
        num_easy: int,
        num_medium: int,
        num_hard: int,
        file: UploadFile | None,
    ):
        try:
            if num_easy < 0 or num_medium < 0 or num_hard < 0:
                raise UnprocessableContentError(
                    message="Number of questions for each level must be non-negative.",
                    type="quiz_generate_error",
                )

            if (num_easy + num_medium + num_hard) <= 0:
                raise UnprocessableContentError(
                    message="Please request at least 1 question to generate a quiz.",
                    type="quiz_generate_error",
                )

            has_valid_file = file is not None and bool((file.filename or "").strip())
            if not has_valid_file and not (prompt or "").strip():
                raise UnprocessableContentError(
                    message="Please enter a topic or upload a PDF document to create a quiz.",
                    type="quiz_generate_error",
                )

            context = await QuizGenService._extract_file_context(file) if has_valid_file else None
            
            logger.debug("Extracted quiz context length: %d chars", len(context) if context else 0)

            response = await QuizGenService.quiz_generate(
                context, prompt, num_easy, num_medium, num_hard
            )
            if not response or not response.get("questions"):
                logger.error("Quiz generation returned empty or invalid response")
                raise UnprocessableContentError(
                    message="Quiz generation returned empty or invalid response",
                    type="quiz_generate_error",
                )

            return response

        except AppException:
            raise
        except Exception as e:
            logger.exception("Failed to generate quiz: %s", str(e))
            raise InternalServerError(
                message="Failed to generate quiz",
                type="quiz_generate_error",
            )