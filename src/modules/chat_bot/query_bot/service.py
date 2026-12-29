import logging

from langchain_core.output_parsers import StrOutputParser

from src.core.config import settings
from src.core.exception import InternalServerError
from src.core.llm import get_groq_llm
from src.core.text_utils import strip_markdown_code_fence
from src.modules.chat_bot.query_bot.prompt import (
    PROMPT_FIX_BUG,
    PROMPT_SQL_ANSWER,
    PROMPT_SQL_QUERY,
    STUDENT_CONSTRAINT,
    TEACHER_CONSTRAINT,
)
from src.modules.chat_bot.query_bot.schemas import (
    AnswerGenerationRequest,
    SQLGenerationRequest,
)
from src.modules.chat_bot.query_bot.sql_guard import (
    build_denial_response,
    detect_student_cheating_intent,
    extract_sql_or_denial,
    sanitize_sql_result,
    validate_and_harden_sql,
)
from src.modules.chat_bot.query_bot.table_info import table_info
from src.modules.chat_bot.schemas import format_chat_history

logger = logging.getLogger(__name__)


class QueryService:

    @staticmethod
    async def generate_sql(request: SQLGenerationRequest) -> dict[str, str]:
        """Bước 1: Chuyển đổi tin nhắn thành câu lệnh SQL an toàn hoặc sửa lỗi SQL."""
        is_student = request.role.strip().lower() == "student"

        # TẦNG 0: Chặn sớm ý định học viên xin câu hỏi / đáp án / mật khẩu Quiz (0 LLM call)
        if is_student:
            early_denial = detect_student_cheating_intent(request.message)
            if early_denial is not None:
                logger.warning(
                    "Blocked student quiz-cheating intent at Layer 0 (user_id=%s)",
                    request.user_id,
                )
                return {
                    "response": early_denial,
                    "type": "query_response",
                }

        # TẦNG 1: Bơm ràng buộc vai trò động vào Prompt
        current_role_constraint = (
            STUDENT_CONSTRAINT.format(user_id=request.user_id)
            if is_student
            else TEACHER_CONSTRAINT.format(user_id=request.user_id)
        )

        # NẾU MOODLE BÁO LỖI SQL (Quay lại sửa lỗi)
        if request.previous_error_sql and request.sql_error_msg:
            try:
                chain = (
                    PROMPT_FIX_BUG
                    | get_groq_llm(settings.LLM_STRONG_MODEL, temperature=0)
                    | StrOutputParser()
                )
                execute_query = await chain.ainvoke(
                    {
                        "chat_history": format_chat_history(request.chat_history),
                        "role_constraint": current_role_constraint,
                        "user_id": request.user_id,
                        "question": request.message,
                        "database_structure": table_info,
                        "previous_error_sql_code": request.previous_error_sql,
                        "error": request.sql_error_msg,
                    }
                )
            except Exception as e:
                logger.exception("Failed to fix SQL")
                raise InternalServerError(
                    message=f"Failed to fix SQL: {e}",
                    type="fix_sql_error",
                ) from e

        # NẾU LÀ LẦN ĐẦU TIÊN TẠO SQL
        else:
            try:
                chain = (
                    PROMPT_SQL_QUERY
                    | get_groq_llm(settings.LLM_STRONG_MODEL, temperature=0)
                    | StrOutputParser()
                )
                execute_query = await chain.ainvoke(
                    {
                        "chat_history": format_chat_history(request.chat_history),
                        "role_constraint": current_role_constraint,
                        "user_id": request.user_id,
                        "question": request.message,
                        "database_structure": table_info,
                    }
                )
            except Exception as e:
                logger.exception("Failed to generate SQL")
                raise InternalServerError(
                    message=f"Failed to generate SQL: {e}",
                    type="generate_sql_error",
                ) from e

        # Trích xuất SQL hoặc thông báo từ chối chủ động ACCESS_DENIED từ LLM
        try:
            sql_code, llm_denial_html = extract_sql_or_denial(execute_query)
        except ValueError as e:
            logger.warning("Failed to extract SELECT SQL from LLM output: %r", execute_query[:300])
            raise InternalServerError(
                message="Failed to extract valid SQL query from LLM response",
                type="generate_sql_error",
            ) from e

        if llm_denial_html is not None:
            logger.info(
                "LLM actively denied unauthorized SQL request (role=%s, user_id=%s)",
                request.role,
                request.user_id,
            )
            return {
                "response": llm_denial_html,
                "type": "query_response",
            }

        # TẦNG 2: Kiểm duyệt bảo mật SQL tất định (Allowlist, Forbidden Columns/Wildcards, Student Guard, LIMIT)
        is_valid, hardened_sql, reason = validate_and_harden_sql(
            sql_code or "",
            role=request.role,
            user_id=request.user_id,
        )
        if not is_valid:
            logger.warning(
                "SQL Guard blocked query (role=%s, user_id=%s): %s | sql=%r",
                request.role,
                request.user_id,
                reason,
                (sql_code or "")[:300],
            )
            return {
                "response": build_denial_response(is_student=is_student, technical_reason=reason),
                "type": "query_response",
            }

        logger.info("Finished generating verified SQL for %s", request.role)
        logger.debug("SQL CODE:\n%s", hardened_sql)

        return {
            "sql_query": hardened_sql,
            "type": "sql_response",
        }

    @staticmethod
    async def generate_answer(request: AnswerGenerationRequest) -> dict[str, str]:
        """Bước 2: Chuyển kết quả truy vấn (đã làm sạch ở Tầng 3) thành câu trả lời thân thiện."""
        safe_result = sanitize_sql_result(request.sql_result)
        try:
            chain = (
                PROMPT_SQL_ANSWER
                | get_groq_llm(settings.LLM_FAST_MODEL, temperature=0)
                | StrOutputParser()
            )
            response = await chain.ainvoke(
                {
                    "chat_history": format_chat_history(request.chat_history),
                    "question": request.message,
                    "result": safe_result,
                }
            )
        except Exception as e:
            logger.exception("Failed to generate SQL answer")
            raise InternalServerError(
                message=f"Failed to generate SQL answer: {e}",
                type="generate_sql_answer_error",
            ) from e

        cleaned_response = strip_markdown_code_fence(response)
        logger.info("Finished generating SQL answer")
        logger.debug("SQL answer:\n%s", cleaned_response)

        return {
            "response": cleaned_response,
            "type": "query_response",
        }
