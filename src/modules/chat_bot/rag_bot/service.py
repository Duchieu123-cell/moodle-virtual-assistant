import asyncio
import logging
from typing import Any

from langchain_core.output_parsers import StrOutputParser

from src.core.config import settings
from src.core.llm import get_groq_llm
from src.core.text_utils import clamp_text, safe_int
from src.modules.chat_bot.rag_bot.prompt import (
    PROMPT_CHOOSE_DOCS,
    PROMPT_RAG,
)
from src.modules.chat_bot.rag_bot.query_refiner import QueryRefiner
from src.modules.chat_bot.rag_bot.schemas import ChosenDocuments, Doc
from src.modules.chat_bot.rag_bot.web_search import (
    MOODLE_WEB_REF_MAX_LEN,
    WebSearchService,
)
from src.modules.chat_bot.schemas import (
    ChatTurn,
    format_chat_history,
)
from src.modules.vector_database.vector_db import VectorDatabaseSingleton

logger = logging.getLogger(__name__)


class RagService:
    SEARCH_K_RETURN = 3
    SEARCH_K_SEARCH = 15
    RERANK_THRESHOLD = 0.8

    vector_db: Any = None

    @classmethod
    def _get_vector_db(cls):
        """Khởi tạo lazy VectorDatabaseSingleton."""
        if cls.vector_db is None:
            cls.vector_db = VectorDatabaseSingleton.get()
        return cls.vector_db

    @staticmethod
    async def web_search_fallback(query: str, max_results: int = 3) -> list[dict]:
        """Ủy quyền sang WebSearchService (giữ tương thích ngược cho caller/test)."""
        return await WebSearchService.search(query, max_results=max_results)

    @classmethod
    async def retrieve(cls, message: str) -> tuple[str | None, list[dict], str]:
        """
        Tìm kiếm tài liệu và format thành context.
        Trả về (None, [], refined_query) nếu không tìm thấy tài liệu phù hợp.
        """
        logger.info("Start RAG retrieval for message: '%s'", message)
        # Lọc nhiễu & Trích xuất trọng tâm cho cả query trước khi search để tăng hiệu quả tìm kiếm
        refined_query = await QueryRefiner.refine(message)
        logger.info("Refined query: '%s'", refined_query)

        translated_refined_query = await QueryRefiner.translate(refined_query)
        logger.info("Translated refined query: '%s'", translated_refined_query)

        # 1. Gọi song song search_with_rerank cho câu gốc đã tinh chỉnh và bản dịch song ngữ
        vector_db = cls._get_vector_db()
        retrieved_docs_for_refined, retrieved_docs_for_translated_refined = await asyncio.gather(
            vector_db.search_with_rerank(
                query=refined_query,
                k_return=cls.SEARCH_K_RETURN,
                k_search=cls.SEARCH_K_SEARCH,
                threshold=cls.RERANK_THRESHOLD,
            ),
            vector_db.search_with_rerank(
                query=translated_refined_query,
                k_return=cls.SEARCH_K_RETURN,
                k_search=cls.SEARCH_K_SEARCH,
                threshold=cls.RERANK_THRESHOLD,
            ),
        )

        # Khử trùng lặp theo nội dung khi gộp kết quả từ 2 truy vấn song ngữ
        seen_contents = set()
        retrieved_docs = []
        for doc in (*retrieved_docs_for_refined, *retrieved_docs_for_translated_refined):
            if doc.page_content not in seen_contents:
                seen_contents.add(doc.page_content)
                retrieved_docs.append(doc)

        # 2. Kiểm tra danh sách rỗng (Empty List Check)
        if not retrieved_docs:
            logger.info("No documents passed the relevance threshold")
            return None, [], refined_query

        candidates_context = "".join(
            f"--- (ID: {i}, Source: {doc.metadata.get('filename')}) ---\n{doc.page_content}\n\n"
            for i, doc in enumerate(retrieved_docs)
        )

        # 2.1. Chọn lọc tài liệu phù hợp nhất bằng prompt chuyên dụng
        choose_chain = (
            PROMPT_CHOOSE_DOCS
            | get_groq_llm(settings.LLM_STRONG_MODEL, temperature=0.2).with_structured_output(
                ChosenDocuments, method="json_mode"
            )
        )
        response: ChosenDocuments = await choose_chain.ainvoke(
            {"input": message, "documents": candidates_context}
        )
        chosen_ids: list[Doc] = response.list_ids if response and response.list_ids else []
        if not chosen_ids:
            logger.info("No documents were chosen by the LLM")
            return None, [], refined_query

        logger.info("Chosen document IDs: %s", chosen_ids)

        # 2.2. Lọc lại retrieved_docs chỉ giữ những doc có ID trong chosen_ids
        retrieved_docs = [
            retrieved_docs[i.id] for i in chosen_ids if 0 <= i.id < len(retrieved_docs)
        ]

        if not retrieved_docs:
            logger.info("No documents passed the relevance threshold")
            return None, [], refined_query

        logger.info("Retrieved %d documents after filtering by chosen IDs", len(retrieved_docs))

        # 3. Xử lý tài liệu để tạo context trả về
        context_parts: list[str] = []
        fileinfos: list[dict[str, Any]] = []
        for i, doc in enumerate(retrieved_docs):
            metadata = doc.metadata or {}
            filename = (
                clamp_text(str(metadata.get("filename") or "Tài liệu"), MOODLE_WEB_REF_MAX_LEN)
                or "Tài liệu"
            )
            page = safe_int(metadata.get("page"), default=0)
            fileurl = str(metadata.get("fileurl") or "").strip()

            context_parts.append(
                f"--- Doc {i + 1}: {filename}, page: {page} ---\nContent: {doc.page_content}\n\n"
            )

            if fileurl:
                fileinfo = {
                    "filename": filename,
                    "fileurl": fileurl,
                    "pagenumber": page,
                }
                if fileinfo not in fileinfos:
                    fileinfos.append(fileinfo)

        context = "".join(context_parts)
        logger.debug("Final context for RAG:\n%s", context)

        return context, fileinfos, refined_query

    @classmethod
    async def rag(cls, message: str, chat_history: list[ChatTurn]) -> dict[str, Any]:
        # 1. Gọi hàm retrieve
        context, fileinfos, refined_query = await cls.retrieve(message)
        websearchinfos: list[dict[str, str]] = []

        # 2. Xử lý trường hợp context rỗng -> Fallback sang Web Search
        if not context:
            logger.info("Current knowledge base is empty for this query. Falling back to Web Search...")

            search_keyword = await QueryRefiner.rewrite_for_web(
                message,
                chat_history,
                fallback_query=refined_query,
            )
            web_results = await cls.web_search_fallback(search_keyword)
            logger.info("Web search results: %d", len(web_results))

            if not web_results:
                logger.info("Web search returned no results. Returning default response.")
                return {
                    "response": "<p>Xin lỗi, tôi không tìm thấy thông tin trong cơ sở dữ liệu và cả trên Internet để trả lời bạn.</p>",
                    "fileinfos": [],
                    "websearchinfos": [],
                    "type": "rag_response",
                }

            context_parts: list[str] = []
            seen_urls: set[str] = set()
            for i, res in enumerate(web_results):
                title = res.get("title", "Unknown Title")
                url = res.get("link", "")
                snippet = res.get("snippet", "")

                context_parts.append(f"--- Web Source {i + 1}: {title} ---\nContent: {snippet}\n\n")

                if url and url not in seen_urls:
                    seen_urls.add(url)
                    websearchinfos.append({"title": title, "url": url})

            context = "".join(context_parts)
            logger.info("Web search context prepared with %d sources", len(websearchinfos))
            logger.debug("Web search context:\n%s", context)

        # 3. Nếu có Context (từ Local DB hoặc Web), gọi LLM sinh câu trả lời
        try:
            chain = (
                PROMPT_RAG
                | get_groq_llm(settings.LLM_FAST_MODEL, temperature=0.4)
                | StrOutputParser()
            )
            response = await chain.ainvoke(
                {
                    "chat_history": format_chat_history(chat_history),
                    "context": context,
                    "input": message,
                }
            )

            logger.info("RAG response generated successfully")
            logger.debug("RAG response:\n%s", response)

            return {
                "response": response,
                "fileinfos": fileinfos,
                "websearchinfos": websearchinfos,
                "type": "rag_response",
            }

        except Exception as e:
            logger.exception("Failed to generate RAG response: %s", e)
            return {
                "response": "<p>Xin lỗi, hệ thống đang gặp sự cố khi xử lý câu trả lời. Vui lòng thử lại sau.</p>",
                "fileinfos": [],
                "websearchinfos": [],
                "type": "rag_response",
            }
