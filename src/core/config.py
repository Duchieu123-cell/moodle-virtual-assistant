from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PINECONE_API_KEY: str
    GROQ_API_KEY: str
    GEMINI_API_KEY: str | None = None
    TAVILY_API_KEY: str | None = None
    ES_URL: str | None = None
    VECTOR_INDEX_NAME: str = "moodle-files"
    PROJECT_NAME: str = "moodle-virtual-assistant"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING"] = "INFO"
    APP_TIMEZONE: str = "Asia/Ho_Chi_Minh"

    # Cấu hình tập trung các model LLM Groq dùng chung trên toàn hệ thống
    LLM_STRONG_MODEL: str = "openai/gpt-oss-120b"
    LLM_FAST_MODEL: str = "openai/gpt-oss-20b"

    # Vision multi-provider settings (Groq + Google AI Studio Gemini fallback)
    VISION_PRIMARY_PROVIDER: Literal["groq", "gemini"] = "groq"
    GROQ_VISION_MODEL: str = "qwen/qwen3.8-27b"
    GEMINI_VISION_MODELS: str = "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-3.5-flash-lite"
    VISION_MIN_INTERVAL_SECONDS: float = 1.2

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()