from langchain_core.output_parsers import StrOutputParser
from src.modules.chat_bot.talk_bot.prompt import (
    PROMPT_TALK,
    PROMPT_TITLE_MAKING,
)
from langchain_groq import ChatGroq
from src.core.config import settings
from src.modules.chat_bot.schemas import (
    format_chat_history,
    ChatTurn,
)
from src.core.exception import InternalServerError
import html
import logging
import re

GROQ_API_KEY = settings.GROQ_API_KEY
TITLE_MAX_LENGTH = 80
BOT_PREVIEW_MAX_CHARS = 500
FALLBACK_TITLE_MAX_LENGTH = 50
logger = logging.getLogger(__name__)


class TalkService:

    @staticmethod
    def _strip_html_for_summary(raw_text: str, max_chars: int = BOT_PREVIEW_MAX_CHARS) -> str:
        plain = html.unescape(re.sub(r"<[^>]+>", " ", str(raw_text or "")))
        collapsed = re.sub(r"\s+", " ", plain).strip()
        if len(collapsed) > max_chars:
            return collapsed[:max_chars].rstrip() + "..."
        return collapsed

    @staticmethod
    def _clean_generated_title(raw_title: str, max_len: int = TITLE_MAX_LENGTH) -> str:
        text = str(raw_title or "").replace("\r", " ").replace("\n", " ").strip()
        text = text.strip(" \t\"'`*_–-#")
        text = re.sub(r"\s+", " ", text).strip()
        text = text.rstrip(".")
        if len(text) > max_len:
            truncated = text[:max_len].rsplit(" ", 1)[0].strip()
            text = truncated if truncated else text[:max_len].strip()
        return text

    @staticmethod
    def _fallback_title(first_user_msg: str, max_len: int = FALLBACK_TITLE_MAX_LENGTH) -> str:
        cleaned = re.sub(r"\s+", " ", str(first_user_msg or "")).strip()
        if not cleaned:
            return "Cuộc trò chuyện mới"
        if len(cleaned) <= max_len:
            return cleaned
        truncated = cleaned[:max_len].rsplit(" ", 1)[0].strip()
        base = truncated if truncated else cleaned[:max_len].strip()
        return f"{base}..."

    @staticmethod
    async def talk(user_msg: str, chat_history: list[ChatTurn]) -> dict[str, str]:
        try:
            chain = (
                PROMPT_TALK
                | ChatGroq(
                    model_name="openai/gpt-oss-20b",
                    temperature=0.7,
                    groq_api_key=GROQ_API_KEY,
                )
                | StrOutputParser()
            )
            response: str = await chain.ainvoke({
                "chat_history": format_chat_history(chat_history),
                "input": user_msg,
            })
        except Exception as e:
            logger.exception("Failed to generate talk response for user message: %s", user_msg)
            raise InternalServerError(
                message=f"Failed to generate talk response for user message: {user_msg}",
                type="talk_error",
            ) from e

        logger.info("Finished generating talk response for user message: %s", user_msg)

        return {"response": response, "type": "talk"}

    @staticmethod
    async def make_title_for_new_conversation(
        first_user_msg: str, first_bot_response: str
    ) -> str:
        """Tạo tiêu đề ngắn gọn cho hội thoại mới; tự fallback an toàn nếu LLM lỗi/rỗng."""
        bot_preview = TalkService._strip_html_for_summary(first_bot_response)
        try:
            chain = (
                PROMPT_TITLE_MAKING
                | ChatGroq(
                    model_name="openai/gpt-oss-20b",
                    temperature=0,
                    groq_api_key=GROQ_API_KEY,
                )
                | StrOutputParser()
            )
            raw_title: str = await chain.ainvoke({
                "first_user_msg": first_user_msg,
                "first_bot_response": bot_preview,
            })
            cleaned_title = TalkService._clean_generated_title(raw_title)
            if cleaned_title:
                logger.info("Finished generating title for new conversation: %s", cleaned_title)
                return cleaned_title
            logger.warning("Title LLM returned empty string, using fallback title.")
        except Exception as e:
            logger.warning(
                "Failed to generate title via LLM (%s); using fallback title.", e
            )

        return TalkService._fallback_title(first_user_msg)