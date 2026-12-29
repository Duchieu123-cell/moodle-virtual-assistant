import asyncio
import logging
from typing import Any

from src.modules.chat_bot.query_bot.schemas import (
    AnswerGenerationRequest,
    SQLGenerationRequest,
)
from src.modules.chat_bot.query_bot.service import QueryService
from src.modules.chat_bot.query_bot.sql_guard import detect_student_cheating_intent
from src.modules.chat_bot.rag_bot.service import RagService
from src.modules.chat_bot.schemas import Message
from src.modules.chat_bot.talk_bot.service import TalkService
from src.modules.chat_bot.intent_classifier import IntentClassifierSingleton

logger = logging.getLogger(__name__)


class ChatService:
    intent_classifier: Any = None

    @classmethod
    def _get_intent_classifier(cls):
        """Khởi tạo lazy IntentClassifierSingleton (hỗ trợ inject mock khi test)."""
        if cls.intent_classifier is None:
            cls.intent_classifier = IntentClassifierSingleton.get()
        return cls.intent_classifier

    @staticmethod
    async def _attach_title_if_new(user_msg: str, chat_history: list, response: dict) -> dict:
        if not chat_history and isinstance(response, dict):
            bot_text = str(response.get("response", "") or "")
            title_of_new_conversation = await TalkService.make_title_for_new_conversation(
                first_user_msg=user_msg,
                first_bot_response=bot_text,
            )
            logger.info("Generated title for new conversation: %s", title_of_new_conversation)
            response["new_conversation_title"] = title_of_new_conversation
        return response

    @classmethod
    async def chat(cls, data: Message) -> dict[str, Any]:
        user_msg = data.message

        # 0. Tầng 0 Pre-Router Guard (Tất định, 0 Embedding, 0 LLM):
        # Chặn sớm học viên hỏi câu hỏi / đáp án / mật khẩu Quiz ngay trước IntentClassifier
        # để tránh bị tên Quiz chứa từ khóa chuyên ngành (vd: Quiz1-AlgorithmComplexity) kéo sang RAG.
        if data.role.strip().lower() == "student":
            early_denial = detect_student_cheating_intent(user_msg)
            if early_denial is not None:
                logger.warning(
                    "Blocked student quiz-cheating intent at ChatService Layer 0 (user_id=%s)",
                    data.user_id,
                )
                response: dict[str, Any] = {
                    "response": early_denial,
                    "type": "query_response",
                }
                if not data.chat_history:
                    response["new_conversation_title"] = "Yêu cầu không được phép"
                return response

        # 1. Phân loại Intent bằng Machine Learning (bọc to_thread để không chặn event loop)
        logger.info("Start to classify intent for '%s'", user_msg)
        classifier = cls._get_intent_classifier()
        intent_label: int = await asyncio.to_thread(classifier.predict, user_msg)
        logger.info("Detected intent for '%s': %d", user_msg, intent_label)

        # 2. Định tuyến (Routing)
        if intent_label == 1:
            # Intent: Hỏi kiến thức (RAG)
            response = await RagService.rag(user_msg, data.chat_history)
            return await cls._attach_title_if_new(user_msg, data.chat_history, response)

        if intent_label == 2:
            # Intent: Hỏi thông tin cá nhân/DB (Query)
            # Không cần kiểm tra đoạn chat mới vì đang ở bước 1
            # là chuyển đổi tin nhắn thành mã SQL (generate_sql)
            # Việc tạo title cho đoạn chat mới sẽ được kiểm tra và tạo ở bước 2
            # là chuyển kết quả truy vấn thành câu trả lời thân thiện (generate_answer)
            return await QueryService.generate_sql(
                SQLGenerationRequest(
                    message=user_msg,
                    user_id=data.user_id,
                    role=data.role,
                    chat_history=data.chat_history,
                )
            )

        # Intent: Chitchat/System Info (Talk)
        response = await TalkService.talk(user_msg, data.chat_history)
        return await cls._attach_title_if_new(user_msg, data.chat_history, response)

    @staticmethod
    async def generate_sql(request: SQLGenerationRequest) -> dict[str, str]:
        return await QueryService.generate_sql(request)

    @classmethod
    async def generate_answer(cls, request: AnswerGenerationRequest) -> dict[str, Any]:
        response = await QueryService.generate_answer(request)
        return await cls._attach_title_if_new(
            request.message, request.chat_history, response
        )