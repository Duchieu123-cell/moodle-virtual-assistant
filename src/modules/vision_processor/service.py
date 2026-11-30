import asyncio
import base64
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import io
import logging
import time
from typing import Literal

import httpx
from langchain_core.messages import HumanMessage
from langchain_groq import ChatGroq
from PIL import Image

from src.core.config import settings

logger = logging.getLogger(__name__)

# Prompt tối ưu riêng cho Slide bài giảng & Giáo trình phục vụ RAG
SYSTEM_PROMPT = """Bạn là chuyên gia phân tích tài liệu kỹ thuật và học thuật cho hệ thống RAG.
Hình ảnh được cung cấp là một trang Slide bài giảng hoặc một trang Giáo trình.
Nhiệm vụ của bạn là trích xuất thông tin từ CÁC THÀNH PHẦN TRỰC QUAN (Sơ đồ, Lưu đồ, Biểu đồ, Bảng biểu, Công thức toán học/hóa học, hoặc Ảnh chụp màn hình code/kiến trúc).

QUY TẮC BẮT BUỘC:
1. KHÔNG chép lại các đoạn văn bản/gạch đầu dòng thông thường đã hiển thị rõ trên trang (vì hệ thống đã trích xuất text riêng), chỉ dùng chúng để hiểu ngữ cảnh.
2. Nếu có Lưu đồ (Flowchart) / Sơ đồ kiến trúc (Architecture Diagram): Mô tả rõ luồng đi, các thành phần và mối quan hệ nhân quả/thứ tự (VD: A -> B -> C).
3. Nếu có Biểu đồ (Chart/Graph): Nêu rõ tên biểu đồ, ý nghĩa các trục (X, Y), số liệu nổi bật và xu hướng chính.
4. Nếu có Bảng biểu (Table) hoặc Công thức phức tạp: Chuyển đổi chính xác sang định dạng Markdown Table hoặc LaTeX.
5. Nếu trang CHỈ chứa hình ảnh trang trí, ảnh minh họa chung chung (con người, phong cảnh, logo, icon) không mang kiến thức học thuật, hoặc không có biểu đồ/sơ đồ nào có ý nghĩa: Chỉ trả về đúng từ khóa: SKIP_IMAGE (không giải thích gì thêm).
"""

GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 35.0
DEFAULT_TRANSIENT_COOLDOWN_SECONDS = 10.0
MAX_BOUNDED_COOLDOWN_WAIT_SECONDS = 15.0
VISION_HTTP_TIMEOUT_SECONDS = 45.0
MAX_IMAGE_CACHE_SIZE = 256


class _RateLimitError(Exception):
    def __init__(self, message: str, retry_after: float = DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS):
        super().__init__(message)
        self.retry_after = max(1.0, float(retry_after))


class _PermanentProviderError(Exception):
    pass


class _TransientProviderError(Exception):
    pass


@dataclass
class _VisionEndpointState:
    provider: Literal["groq", "gemini"]
    model: str
    cooldown_until: float = 0.0
    last_call_at: float = 0.0
    disabled: bool = False
    disabled_reason: str = ""

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"


def _parse_retry_after(headers: dict | None, default: float) -> float:
    if not headers:
        return default
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return default
    try:
        val = float(str(raw).strip())
        if val > 0:
            return min(val, 120.0)
    except ValueError:
        pass
    return default


class VisionProcessService:
    _endpoints: list[_VisionEndpointState] | None = None
    _groq_clients: dict[str, ChatGroq] = {}
    _image_cache: OrderedDict[str, str] = OrderedDict()

    @classmethod
    def reset_state(cls) -> None:
        """Reset trạng thái endpoint/cooldown/cache (hữu ích cho unit tests hoặc reload config)."""
        cls._endpoints = None
        cls._groq_clients = {}
        cls._image_cache = OrderedDict()

    @classmethod
    def _build_endpoints(cls) -> list[_VisionEndpointState]:
        groq_endpoints: list[_VisionEndpointState] = []
        if settings.GROQ_API_KEY and settings.GROQ_VISION_MODEL:
            groq_endpoints.append(
                _VisionEndpointState(provider="groq", model=settings.GROQ_VISION_MODEL.strip())
            )

        gemini_endpoints: list[_VisionEndpointState] = []
        if settings.GEMINI_API_KEY:
            seen: set[str] = set()
            for raw_model in (settings.GEMINI_VISION_MODELS or "").split(","):
                model_id = raw_model.strip()
                if model_id and model_id not in seen:
                    seen.add(model_id)
                    gemini_endpoints.append(
                        _VisionEndpointState(provider="gemini", model=model_id)
                    )

        if settings.VISION_PRIMARY_PROVIDER == "gemini":
            return gemini_endpoints + groq_endpoints
        return groq_endpoints + gemini_endpoints

    @classmethod
    def _get_endpoints(cls) -> list[_VisionEndpointState]:
        if cls._endpoints is None:
            cls._endpoints = cls._build_endpoints()
            logger.info(
                "Initialized Vision provider chain: %s",
                [ep.label for ep in cls._endpoints],
            )
        return cls._endpoints

    @classmethod
    def _get_groq_client(cls, model_name: str) -> ChatGroq:
        client = cls._groq_clients.get(model_name)
        if client is None:
            # max_retries=0 để fast-fail khi gặp 429 và chuyển ngay sang fallback thay vì treo SDK
            client = ChatGroq(
                model_name=model_name,
                groq_api_key=settings.GROQ_API_KEY,
                temperature=0.0,
                max_retries=0,
                timeout=VISION_HTTP_TIMEOUT_SECONDS,
            )
            cls._groq_clients[model_name] = client
        return client

    @staticmethod
    def _encode_image_to_base64_and_hash(
        pil_image: Image.Image, max_size: tuple[int, int] = (1280, 1280)
    ) -> tuple[str, str]:
        """Thu nhỏ ảnh giữ tỷ lệ, nén JPEG chất lượng tối ưu và tính SHA-256 để khử trùng lặp."""
        buffered = io.BytesIO()
        img = pil_image.copy()
        img.thumbnail(max_size, Image.Resampling.LANCZOS)

        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")

        img.save(buffered, format="JPEG", quality=82, optimize=True)
        raw_bytes = buffered.getvalue()
        img_hash = hashlib.sha256(raw_bytes).hexdigest()
        b64 = base64.b64encode(raw_bytes).decode("utf-8")
        return b64, img_hash

    @staticmethod
    def _encode_image_to_base64(pil_image: Image.Image, max_size: tuple = (1280, 1280)) -> str:
        """Giữ tương thích ngược cho caller gọi trực tiếp _encode_image_to_base64."""
        b64, _ = VisionProcessService._encode_image_to_base64_and_hash(pil_image, max_size)
        return b64

    @classmethod
    async def _call_groq_vision(cls, model_name: str, base64_image: str) -> str:
        client = cls._get_groq_client(model_name)
        message = HumanMessage(
            content=[
                {"type": "text", "text": SYSTEM_PROMPT},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"},
                },
            ]
        )
        try:
            response = await client.ainvoke([message])
            return str(getattr(response, "content", "") or "")
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            resp_obj = getattr(exc, "response", None)
            if status_code is None and resp_obj is not None:
                status_code = getattr(resp_obj, "status_code", None)
            headers = getattr(resp_obj, "headers", None) if resp_obj is not None else None
            msg_lower = str(exc).lower()

            if (
                status_code == 429
                or "429" in msg_lower
                or "rate limit" in msg_lower
                or "too many requests" in msg_lower
                or "tokens per minute" in msg_lower
            ):
                retry_after = _parse_retry_after(headers, DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS)
                raise _RateLimitError(str(exc), retry_after=retry_after) from exc

            if status_code in (401, 403, 404):
                raise _PermanentProviderError(f"Groq HTTP {status_code}: {exc}") from exc

            raise _TransientProviderError(str(exc)) from exc

    @classmethod
    async def _call_gemini_vision(cls, model_name: str, base64_image: str) -> str:
        api_key = settings.GEMINI_API_KEY
        if not api_key:
            raise _PermanentProviderError("GEMINI_API_KEY is not configured")

        url = f"{GEMINI_API_BASE_URL}/{model_name}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": SYSTEM_PROMPT},
                        {
                            "inlineData": {
                                "mimeType": "image/jpeg",
                                "data": base64_image,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=VISION_HTTP_TIMEOUT_SECONDS) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except Exception as exc:
            raise _TransientProviderError(f"Gemini network error: {exc}") from exc

        if resp.status_code == 200:
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts") or []
            texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")]
            return "\n".join(texts)

        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp.headers, DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS)
            raise _RateLimitError(
                f"Gemini 429 on {model_name}: {resp.text[:200]}",
                retry_after=retry_after,
            )

        if resp.status_code == 503:
            retry_after = _parse_retry_after(resp.headers, 15.0)
            raise _RateLimitError(
                f"Gemini 503 overloaded on {model_name}",
                retry_after=retry_after,
            )

        if resp.status_code in (401, 403, 404):
            raise _PermanentProviderError(
                f"Gemini HTTP {resp.status_code} on {model_name}: {resp.text[:200]}"
            )

        raise _TransientProviderError(
            f"Gemini HTTP {resp.status_code} on {model_name}: {resp.text[:200]}"
        )

    @classmethod
    async def _invoke_endpoint(cls, ep: _VisionEndpointState, base64_image: str) -> str:
        min_interval = max(0.0, float(settings.VISION_MIN_INTERVAL_SECONDS))
        if min_interval > 0 and ep.last_call_at > 0:
            elapsed = time.monotonic() - ep.last_call_at
            if elapsed < min_interval:
                await asyncio.sleep(min_interval - elapsed)

        ep.last_call_at = time.monotonic()
        if ep.provider == "groq":
            return await cls._call_groq_vision(ep.model, base64_image)
        return await cls._call_gemini_vision(ep.model, base64_image)

    @staticmethod
    def _normalize_vision_output(raw_text: str) -> str:
        content = (raw_text or "").strip()
        if not content or "SKIP_IMAGE" in content or content in ('""', "''"):
            return ""
        return content

    @classmethod
    def _cache_put(cls, img_hash: str, value: str) -> None:
        cls._image_cache[img_hash] = value
        cls._image_cache.move_to_end(img_hash)
        while len(cls._image_cache) > MAX_IMAGE_CACHE_SIZE:
            cls._image_cache.popitem(last=False)

    @classmethod
    async def _attempt_endpoints(
        cls, endpoints: list[_VisionEndpointState], base64_image: str
    ) -> tuple[bool, str]:
        now = time.monotonic()
        for ep in endpoints:
            if ep.disabled or now < ep.cooldown_until:
                continue

            try:
                raw_content = await cls._invoke_endpoint(ep, base64_image)
                normalized = cls._normalize_vision_output(raw_content)
                logger.info("Vision succeeded via %s (chars=%d)", ep.label, len(normalized))
                return True, normalized
            except _RateLimitError as exc:
                ep.cooldown_until = time.monotonic() + exc.retry_after
                logger.warning(
                    "Vision endpoint %s rate-limited; cooling down for %.1fs and failing over: %s",
                    ep.label,
                    exc.retry_after,
                    exc,
                )
            except _PermanentProviderError as exc:
                ep.disabled = True
                ep.disabled_reason = str(exc)
                logger.warning(
                    "Vision endpoint %s disabled for this runtime: %s",
                    ep.label,
                    exc,
                )
            except _TransientProviderError as exc:
                ep.cooldown_until = time.monotonic() + DEFAULT_TRANSIENT_COOLDOWN_SECONDS
                logger.warning(
                    "Vision endpoint %s transient failure; cooling down %.1fs: %s",
                    ep.label,
                    DEFAULT_TRANSIENT_COOLDOWN_SECONDS,
                    exc,
                )

        return False, "error"

    @classmethod
    async def describe_image(cls, pil_image: Image.Image) -> str:
        """
        Gửi ảnh tới chuỗi Vision LLM (Groq + Gemini fallback, có cooldown & cache SHA-256).
        Trả về chuỗi mô tả, chuỗi rỗng "" nếu cần bỏ qua (SKIP_IMAGE), hoặc "error" nếu mọi provider đều lỗi.
        """
        try:
            endpoints = cls._get_endpoints()
            if not endpoints:
                logger.error("No Vision LLM endpoints configured (check GROQ_API_KEY / GEMINI_API_KEY).")
                return "error"

            base64_image, img_hash = await asyncio.to_thread(
                cls._encode_image_to_base64_and_hash, pil_image
            )

            if img_hash in cls._image_cache:
                cls._image_cache.move_to_end(img_hash)
                logger.info("Vision cache hit (sha256=%s...)", img_hash[:10])
                return cls._image_cache[img_hash]

            ok, result = await cls._attempt_endpoints(endpoints, base64_image)
            if ok:
                cls._cache_put(img_hash, result)
                return result

            # Nếu mọi endpoint đều đang cooldown nhưng có endpoint sắp mở lại (<= 15s), đợi 1 nhịp rồi thử lại
            active_eps = [ep for ep in endpoints if not ep.disabled]
            if active_eps:
                now = time.monotonic()
                soonest_wait = min(max(0.0, ep.cooldown_until - now) for ep in active_eps)
                if 0.0 < soonest_wait <= MAX_BOUNDED_COOLDOWN_WAIT_SECONDS:
                    logger.info(
                        "All Vision endpoints cooling down; waiting %.1fs before bounded retry...",
                        soonest_wait,
                    )
                    await asyncio.sleep(soonest_wait + 0.1)
                    ok, result = await cls._attempt_endpoints(endpoints, base64_image)
                    if ok:
                        cls._cache_put(img_hash, result)
                        return result

            logger.error("All configured Vision endpoints failed or remain rate-limited.")
            return "error"

        except Exception as e:
            logger.exception("Vision model failed unexpectedly: %s", str(e))
            return "error"