from functools import lru_cache
from typing import Any

from langchain_groq import ChatGroq

from src.core.config import settings


@lru_cache(maxsize=32)
def _build_cached_groq_llm(
    model_name: str,
    temperature: float,
    max_retries: int,
    timeout: float | None,
    api_key: str,
) -> ChatGroq:
    kwargs: dict[str, Any] = {
        "model_name": model_name,
        "temperature": temperature,
        "groq_api_key": api_key,
        "max_retries": max_retries,
    }
    if timeout is not None:
        kwargs["timeout"] = timeout
    return ChatGroq(**kwargs)


def get_groq_llm(
    model_name: str,
    *,
    temperature: float = 0.0,
    max_retries: int = 2,
    timeout: float | None = None,
) -> ChatGroq:
    """
    Trả về instance ChatGroq được tái sử dụng theo cấu hình (model, temperature, retry, timeout).
    Bao gồm `settings.GROQ_API_KEY` trong cache key để an toàn khi reload/test cấu hình.
    """
    return _build_cached_groq_llm(
        model_name=model_name,
        temperature=float(temperature),
        max_retries=int(max_retries),
        timeout=float(timeout) if timeout is not None else None,
        api_key=settings.GROQ_API_KEY,
    )


def clear_llm_cache() -> None:
    """Xóa cache ChatGroq (hữu ích cho unit tests hoặc khi đổi cấu hình runtime)."""
    _build_cached_groq_llm.cache_clear()
