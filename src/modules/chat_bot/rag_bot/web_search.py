import asyncio
import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from ddgs import DDGS
from lxml import html as lxml_html
from tavily import AsyncTavilyClient

from src.core.config import settings
from src.core.text_utils import clamp_text

logger = logging.getLogger(__name__)

# Giới hạn độ dài cột CHAR(255) của bảng mdl_local_mychatbot_rag_web_references trong Moodle
MOODLE_WEB_REF_MAX_LEN = 255
TAVILY_MIN_SCORE = 0.35
WEB_FETCH_TIMEOUT_SEC = 4.0
WEB_EXCERPT_MAX_CHARS = 1500
_TRACKING_QUERY_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref"}


def clean_url_for_moodle(url: str, max_len: int = MOODLE_WEB_REF_MAX_LEN) -> str | None:
    """Làm sạch tham số tracking và đảm bảo URL nằm trong giới hạn CHAR(255) của Moodle."""
    raw = (url or "").strip()
    if not raw:
        return None

    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None

    if len(raw) <= max_len:
        return raw

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    cleaned = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(filtered_query), "")
    )
    return cleaned if len(cleaned) <= max_len else None


def normalize_web_results(raw_results: list[dict], max_results: int) -> list[dict]:
    """Khử trùng lặp theo URL, lọc kết quả rỗng và chuẩn hóa format cho Moodle/RAG."""
    normalized = []
    seen_urls = set()

    for item in raw_results:
        raw_url = item.get("link") or item.get("url") or item.get("href") or ""
        clean_url = clean_url_for_moodle(raw_url)
        if not clean_url:
            continue

        dedup_key = clean_url.split("#")[0].rstrip("/").lower()
        if dedup_key in seen_urls:
            continue

        title = clamp_text(item.get("title") or clean_url, MOODLE_WEB_REF_MAX_LEN)
        snippet = re.sub(
            r"\s+",
            " ",
            (item.get("snippet") or item.get("content") or item.get("body") or ""),
        ).strip()
        if not snippet:
            continue

        seen_urls.add(dedup_key)
        normalized.append(
            {
                "title": title,
                "link": clean_url,
                "snippet": snippet,
            }
        )
        if len(normalized) >= max_results:
            break

    return normalized


class WebSearchService:
    """Dịch vụ tìm kiếm web fallback 2 tầng bất đồng bộ: Tavily -> DDGS + trích xuất HTML."""

    @staticmethod
    async def _tavily_search(query: str, max_results: int) -> list[dict]:
        """Tầng 1: Truy vấn Tavily Async API và lọc kết quả theo độ liên quan."""
        if not settings.TAVILY_API_KEY:
            return []

        client = AsyncTavilyClient(api_key=settings.TAVILY_API_KEY)
        payload = await client.search(
            query=query,
            search_depth="basic",
            max_results=max_results,
            include_raw_content=False,
            timeout=15.0,
        )
        raw_items = payload.get("results", []) if isinstance(payload, dict) else []
        filtered = []
        for item in raw_items:
            score = item.get("score")
            if score is not None and float(score) < TAVILY_MIN_SCORE:
                continue
            filtered.append(
                {
                    "title": item.get("title", ""),
                    "link": item.get("url", ""),
                    "snippet": item.get("content", ""),
                }
            )
        return normalize_web_results(filtered, max_results)

    @staticmethod
    async def _extract_page_excerpt(
        client: httpx.AsyncClient,
        url: str,
        max_chars: int = WEB_EXCERPT_MAX_CHARS,
    ) -> str:
        """Tải trang HTML bất đồng bộ và trích xuất văn bản chính sạch nhiễu."""
        try:
            resp = await client.get(url)
            if resp.status_code >= 400:
                return ""
            content_type = resp.headers.get("content-type", "").lower()
            if "text/html" not in content_type and "application/xhtml" not in content_type:
                return ""

            doc = lxml_html.fromstring(resp.text)
            for tag in doc.xpath("//script|//style|//noscript|//nav|//footer|//header|//aside"):
                parent = tag.getparent()
                if parent is not None:
                    parent.remove(tag)

            main_nodes = doc.xpath("//article | //main")
            target = main_nodes[0] if main_nodes else doc
            paragraphs = [
                re.sub(r"\s+", " ", p.text_content()).strip()
                for p in target.xpath(".//p | .//li")
            ]
            meaningful = [p for p in paragraphs if len(p) >= 30]
            if not meaningful:
                return ""
            return clamp_text(" ".join(meaningful), max_chars)
        except Exception:
            return ""

    @classmethod
    async def _ddgs_fallback_search(cls, query: str, max_results: int) -> list[dict]:
        """Tầng 2: Tìm kiếm DDGS trên worker thread và làm giàu nội dung bằng httpx/lxml."""
        def _run_ddgs() -> list[dict]:
            return DDGS(timeout=6).text(
                query,
                region="wt-wt",
                safesearch="moderate",
                max_results=max_results,
            )

        raw_items = await asyncio.to_thread(_run_ddgs)
        if not raw_items:
            return []

        base_results = normalize_web_results(raw_items, max_results)
        if not base_results:
            return []

        async with httpx.AsyncClient(
            timeout=WEB_FETCH_TIMEOUT_SEC,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MoodleRAGBot/1.0)"},
        ) as client:
            excerpts = await asyncio.gather(
                *[cls._extract_page_excerpt(client, r["link"]) for r in base_results]
            )

        for result, excerpt in zip(base_results, excerpts):
            if len(excerpt) > len(result["snippet"]):
                result["snippet"] = excerpt

        return base_results

    @classmethod
    async def search(cls, query: str, max_results: int = 3) -> list[dict]:
        """
        Thực hiện tìm kiếm web bất đồng bộ theo 2 tầng (Tavily -> DDGS + trích xuất HTML).
        Output format: [{'title': '...', 'link': '...', 'snippet': '...'}]
        """
        clean_query = (query or "").strip()
        if not clean_query or max_results <= 0:
            return []

        if settings.TAVILY_API_KEY:
            try:
                logger.info("Triggering Tavily Async Search for: '%s'", clean_query)
                tavily_results = await cls._tavily_search(clean_query, max_results)
                if tavily_results:
                    return tavily_results
                logger.info("Tavily returned no qualified results. Falling back to DDGS...")
            except Exception as e:
                logger.exception("Tavily search error: %s. Falling back to DDGS...", e)

        try:
            logger.info("Triggering Async DDGS Fallback Search for: '%s'", clean_query)
            return await cls._ddgs_fallback_search(clean_query, max_results)
        except Exception as e:
            logger.exception("DDGS fallback search error: %s", e)
            return []
