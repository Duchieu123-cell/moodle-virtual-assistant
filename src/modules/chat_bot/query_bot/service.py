import logging
import re

from langchain_core.output_parsers import StrOutputParser

from src.core.config import settings
from src.core.exception import InternalServerError
from src.core.llm import get_groq_llm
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
from src.modules.chat_bot.query_bot.table_info import table_info
from src.modules.chat_bot.schemas import format_chat_history

logger = logging.getLogger(__name__)

_SQL_SELECT_RE = re.compile(r"SELECT\b.*?;", re.IGNORECASE | re.DOTALL)


class QueryService:

    @staticmethod
    def _extract_select_sql(raw_output: str) -> str:
        """Trích xuất câu lệnh SELECT hợp lệ từ output của LLM, hỗ trợ cả trường hợp thiếu dấu ';'."""
        text = (raw_output or "").strip()
        match = _SQL_SELECT_RE.search(text)
        if match:
            return match.group(0).strip()

        # Fallback khi LLM sinh câu SELECT sạch nhưng quên dấu chấm phẩy cuối
        fallback = re.search(r"SELECT\b[\s\S]+", text, re.IGNORECASE)
        if fallback:
            candidate = fallback.group(0).strip().rstrip("`").strip()
            if candidate:
                return candidate if candidate.endswith(";") else f"{candidate};"

        raise ValueError("LLM output did not contain a valid SELECT SQL statement")

    @staticmethod
    async def generate_sql(request: SQLGenerationRequest) -> dict[str, str]:
        """Bước 1: Chuyển đổi tin nhắn thành câu lệnh SQL hoặc Sửa lỗi SQL"""
        is_student = request.role.lower() == "student"
        current_role_constraint = (
            STUDENT_CONSTRAINT.format(user_id=request.user_id)
            if is_student
            else TEACHER_CONSTRAINT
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

        # Trích xuất đúng câu lệnh SQL
        try:
            sql_code = QueryService._extract_select_sql(execute_query)
        except ValueError as e:
            logger.warning("Failed to extract SELECT SQL from LLM output: %r", execute_query[:300])
            raise InternalServerError(
                message="Failed to extract valid SQL query from LLM response",
                type="generate_sql_error",
            ) from e

        # OUTPUT VALIDATION (Kiểm duyệt lớp 2 - Chốt chặn an toàn)
        if is_student:
            # Đảm bảo mã SQL của sinh viên phải chứa thông tin lọc theo ID của họ
            if str(request.user_id) not in sql_code:
                logger.warning(
                    "LLM generated SQL without student user_id filter (user_id=%s)",
                    request.user_id,
                )
                # Vẫn trả về response nhưng là nội dung báo lỗi quyền hạn, không trả về SQL
                return {
                    "response": "Yêu cầu truy vấn thông tin của bạn không hợp lệ cho quyền học viên.",
                    "type": "query_response",
                }

        logger.info("Finished generating SQL for %s", request.role)
        logger.debug("SQL CODE:\n%s", sql_code)

        return {
            "sql_query": sql_code,
            "type": "sql_response",
        }

    @staticmethod
    async def generate_answer(request: AnswerGenerationRequest) -> dict[str, str]:
        """Bước 2: Chuyển kết quả truy vấn thành câu trả lời thân thiện"""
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
                    "result": request.sql_result,
                }
            )
        except Exception as e:
            logger.exception("Failed to generate SQL answer")
            raise InternalServerError(
                message=f"Failed to generate SQL answer: {e}",
                type="generate_sql_answer_error",
            ) from e

        logger.info("Finished generating SQL answer")
        logger.debug("SQL answer:\n%s", response)

        return {
            "response": response,
            "type": "query_response",
        }
