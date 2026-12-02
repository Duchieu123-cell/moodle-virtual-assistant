import asyncio
import html
import json
import logging
import re
import time
from typing import Any, Literal

from langchain_core.output_parsers import StrOutputParser
from langchain_groq import ChatGroq

from src.core.config import settings
from src.core.exception import InternalServerError
from src.modules.docs_suggest_bot.prompt import (
    PROMPT_BATCH_TRANSLATE_QUERIES,
    PROMPT_DOCS_SUGGEST_FOR_LOW_GRADE_QUIZ,
    PROMPT_DOCS_SUGGEST_FOR_QUIZ,
)
from src.modules.docs_suggest_bot.schemas import (
    BatchQueryTranslations,
    DocsSuggestResponse,
    FileInfoItem,
    Question,
    Quiz,
    QuizDocSuggestion,
    Quizzes,
)
from src.modules.vector_database.vector_db import VectorDatabaseSingleton

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"^\s*```(?:html|HTML)?\s*\n?([\s\S]*?)\n?```\s*$")


class DocsSuggestService:
    MODEL_NAME = "openai/gpt-oss-120b"
    TRANSLATE_MODEL_NAME = "openai/gpt-oss-20b"
    BILINGUAL_SEARCH_MODE: Literal["fallback", "always"] = "fallback"
    MAX_BILINGUAL_FALLBACK_QUERIES = 25
    SEARCH_K_RETURN = 1
    SEARCH_K_SEARCH = 10
    RERANK_THRESHOLD = 0.75
    MAX_SEARCH_CONCURRENCY = 5
    MAX_LLM_CONCURRENCY = 3
    MAX_QUERY_CHARS = 500
    MAX_ANSWER_RESERVE_CHARS = 180
    MAX_QUESTION_CHARS_IN_PROMPT = 280
    MAX_PROMPT_QA_CHARS = 4_000
    MAX_PROMPT_DOCS_CHARS = 12_000
    MAX_EXCERPT_CHARS = 900

    vector_db: Any = None
    _llm: Any = None
    _translate_llm: Any = None

    @classmethod
    def _get_vector_db(cls):
        """Khởi tạo lazy VectorDatabaseSingleton (hỗ trợ inject mock khi test)."""
        if cls.vector_db is None:
            cls.vector_db = VectorDatabaseSingleton.get()
        return cls.vector_db

    @classmethod
    def _get_llm(cls) -> ChatGroq:
        """Tái sử dụng instance ChatGroq thay vì khởi tạo mới trên mỗi quiz."""
        if cls._llm is None:
            cls._llm = ChatGroq(
                model_name=cls.MODEL_NAME,
                temperature=0,
                groq_api_key=settings.GROQ_API_KEY,
            )
        return cls._llm

    @classmethod
    def _get_translate_llm(cls) -> ChatGroq:
        """Tái sử dụng instance ChatGroq nhẹ (gpt-oss-20b) cho bước dịch batch song ngữ."""
        if cls._translate_llm is None:
            cls._translate_llm = ChatGroq(
                model_name=cls.TRANSLATE_MODEL_NAME,
                temperature=0,
                groq_api_key=settings.GROQ_API_KEY,
            )
        return cls._translate_llm

    @classmethod
    async def _translate_queries_batch(cls, queries: list[str]) -> dict[str, str]:
        """
        Dịch hàng loạt các query cần tìm kiếm song ngữ (VI <-> EN) trong DUY NHẤT 1 lần gọi LLM JSON.
        Trả về {original_query: translated_query}; tự động degrade về {} nếu LLM lỗi.
        """
        if not queries:
            return {}

        payload = [{"id": idx, "query": q} for idx, q in enumerate(queries)]
        queries_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        try:
            translate_llm = cls._get_translate_llm()
            chain = (
                PROMPT_BATCH_TRANSLATE_QUERIES
                | translate_llm.with_structured_output(
                    BatchQueryTranslations,
                    method="json_mode",
                )
            )
            result: BatchQueryTranslations = await chain.ainvoke(
                {"queries_json": queries_json}
            )
            items = getattr(result, "items", None) or []
            translations: dict[str, str] = {}
            for item in items:
                if not isinstance(item.id, int) or not (0 <= item.id < len(queries)):
                    continue
                original = queries[item.id]
                translated = cls._clean_text(item.translated_query)[: cls.MAX_QUERY_CHARS]
                if not translated or translated.lower() == original.lower():
                    continue
                translations[original] = translated
            return translations
        except Exception as exc:
            logger.warning(
                "Batch bilingual translation failed (%s); falling back to Pass 1 results.",
                exc,
            )
            return {}

    @staticmethod
    def _clean_text(text: str | None) -> str:
        """Decode HTML entities từ Moodle (strip_tags không decode &nbsp;/&amp;) và gom khoảng trắng."""
        if not text:
            return ""
        unescaped = html.unescape(str(text))
        return re.sub(r"\s+", " ", unescaped).strip()

    @classmethod
    def _build_question_query(cls, question: Question) -> str:
        """Tạo query gọn cho Hybrid Search + CrossEncoder, luôn giữ phần đáp án đúng."""
        q_text = cls._clean_text(question.question_content)
        clean_answers = [
            ans for ans in (cls._clean_text(a) for a in question.answers) if ans
        ]
        answers_text = " ".join(clean_answers)

        if not q_text and not answers_text:
            return ""
        if not answers_text:
            return q_text[: cls.MAX_QUERY_CHARS]
        if not q_text:
            return answers_text[: cls.MAX_QUERY_CHARS]

        if len(q_text) + 1 + len(answers_text) <= cls.MAX_QUERY_CHARS:
            return f"{q_text} {answers_text}"

        # Dành ngân sách đảm bảo phần đáp án đúng không bị cắt mất khi câu hỏi quá dài
        ans_budget = min(len(answers_text), cls.MAX_ANSWER_RESERVE_CHARS)
        q_budget = max(80, cls.MAX_QUERY_CHARS - ans_budget - 1)
        return f"{q_text[:q_budget].rstrip()} {answers_text[:ans_budget].rstrip()}".strip()

    @staticmethod
    def _extract_doc_info(doc: Any) -> tuple[str, str, int, int, float, str] | None:
        """Trích xuất metadata an toàn, bỏ qua chunk thiếu trường bắt buộc thay vì crash TypeError."""
        metadata = getattr(doc, "metadata", None) or {}
        filename = str(metadata.get("filename") or "").strip()
        fileurl = str(metadata.get("fileurl") or "").strip()
        raw_page = metadata.get("page")

        if not filename or not fileurl or raw_page is None:
            logger.warning(
                "Skipping retrieved doc with incomplete metadata (filename=%r, page=%r).",
                filename,
                raw_page,
            )
            return None

        try:
            page = int(raw_page)
        except (TypeError, ValueError):
            logger.warning(
                "Skipping retrieved doc with non-integer page metadata (filename=%r, page=%r).",
                filename,
                raw_page,
            )
            return None

        raw_start = metadata.get("start_index")
        try:
            start_index = int(raw_start) if raw_start is not None else 0
        except (TypeError, ValueError):
            start_index = 0

        raw_score = metadata.get("rerank_score")
        try:
            score = float(raw_score) if raw_score is not None else 0.0
        except (TypeError, ValueError):
            score = 0.0

        content = str(getattr(doc, "page_content", "") or "").strip()
        return filename, fileurl, page, start_index, score, content

    @staticmethod
    def _format_score_summary(grade: float | None, sumgrade: float | None) -> str:
        """Định dạng kết quả điểm an toàn, tránh 'only None out of None'."""
        if grade is not None and sumgrade is not None and sumgrade > 0:
            pct = (grade / sumgrade) * 100.0
            return f"{grade:g}/{sumgrade:g} ({pct:.1f}%)"
        return "chưa đạt mức yêu cầu"

    @classmethod
    def _build_no_docs_html(cls, quiz: Quiz) -> str:
        """Tạo phản hồi HTML thân thiện khi khóa học chưa có tài liệu khớp (không gọi LLM tránh ảo giác)."""
        safe_quiz_name = html.escape(quiz.quiz_name)
        if quiz.type == "lowscore":
            score_summary = html.escape(cls._format_score_summary(quiz.grade, quiz.sumgrade))
            return (
                f"<p>Kết quả gần nhất của bạn ở bài <strong>{safe_quiz_name}</strong> là "
                f"<strong>{score_summary}</strong> — đừng nản lòng nhé, hãy dành thêm chút thời gian "
                f"ôn lại kiến thức nền tảng cho lần làm bài tiếp theo.</p>"
                f"<p>Hiện tại hệ thống chưa tìm thấy tài liệu bài giảng nào trong khóa học khớp trực tiếp "
                f"với nội dung câu hỏi của bài quiz này. Bạn có thể xem lại ghi chú trên lớp hoặc trao đổi "
                f"thêm với giảng viên để ôn tập hiệu quả hơn.</p>"
            )
        return (
            f"<p>Hệ thống chưa tìm thấy tài liệu bài giảng nào trong khóa học khớp trực tiếp với nội dung "
            f"câu hỏi của bài <strong>{safe_quiz_name}</strong>. Bạn hãy xem lại slide/ghi chú bài giảng "
            f"liên quan trước khi làm bài nhé!</p>"
        )

    @staticmethod
    def _clean_llm_html(raw_text: str) -> str:
        """Loại bỏ markdown code fence nếu LLM lỡ sinh ra và chuẩn hóa khoảng trắng."""
        cleaned = (raw_text or "").strip()
        match = _CODE_FENCE_RE.match(cleaned)
        if match:
            cleaned = match.group(1).strip()
        return cleaned

    @classmethod
    def _build_compact_docs_json(cls, chunk_map: dict[tuple[str, int, int], dict[str, Any]]) -> str:
        """
        Xếp hạng các đoạn trích theo mức độ trọng tâm (số câu hỏi khớp & rerank_score),
        giới hạn trong ngân sách ký tự và serialize UTF-8 (ensure_ascii=False) để tiết kiệm token.
        """
        ranked_chunks = sorted(
            chunk_map.values(),
            key=lambda item: (
                -item["hit_count"],
                -item["best_score"],
                item["filename"],
                item["page"],
                item["start_index"],
            ),
        )

        grouped: dict[tuple[str, int], list[str]] = {}
        used_chars = 0

        for item in ranked_chunks:
            excerpt = item["content"][: cls.MAX_EXCERPT_CHARS].strip()
            if not excerpt:
                continue

            entry_cost = len(excerpt) + 48
            if grouped and used_chars + entry_cost > cls.MAX_PROMPT_DOCS_CHARS:
                # Đảm bảo giữ phần còn lại nếu còn ít nhất 200 ký tự ngân sách
                remaining = cls.MAX_PROMPT_DOCS_CHARS - used_chars - 48
                if remaining >= 200:
                    excerpt = excerpt[:remaining].rstrip() + "..."
                    key = (item["filename"], item["page"])
                    grouped.setdefault(key, []).append(excerpt)
                break

            key = (item["filename"], item["page"])
            grouped.setdefault(key, []).append(excerpt)
            used_chars += entry_cost

        compact_list = [
            {
                "filename": filename,
                "page": page,
                "excerpts": excerpts,
            }
            for (filename, page), excerpts in sorted(grouped.items())
        ]
        return json.dumps(compact_list, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    async def get_docs_suggestion(cls, quiz: Quiz, question_answers: str, docs_json: str) -> str:
        try:
            llm = cls._get_llm()
            if quiz.type == "lowscore":
                chain = PROMPT_DOCS_SUGGEST_FOR_LOW_GRADE_QUIZ | llm | StrOutputParser()
                raw_response = await chain.ainvoke(
                    {
                        "quiz_name": quiz.quiz_name,
                        "score_summary": cls._format_score_summary(quiz.grade, quiz.sumgrade),
                        "question_answers": question_answers,
                        "docs_json": docs_json,
                    }
                )
            else:
                chain = PROMPT_DOCS_SUGGEST_FOR_QUIZ | llm | StrOutputParser()
                raw_response = await chain.ainvoke(
                    {
                        "quiz_name": quiz.quiz_name,
                        "question_answers": question_answers,
                        "docs_json": docs_json,
                    }
                )

            cleaned = cls._clean_llm_html(raw_response)
            if not cleaned:
                raise ValueError("LLM returned empty suggestion content")
            return cleaned
        except Exception as e:
            logger.error(
                "Failed to get document suggestions for quiz_id=%s: %s",
                quiz.quiz_id,
                str(e),
            )
            raise InternalServerError(
                message="Failed to get document suggestions",
                type="docs_suggest_error",
            ) from e

    @classmethod
    async def check_docs(cls, request: Quizzes) -> DocsSuggestResponse:
        if not request.quizzes_data:
            return DocsSuggestResponse(docs_data=[])

        started_at = time.perf_counter()
        vector_db = cls._get_vector_db()

        # 1. Chuẩn hóa & gom các cặp (course_name, query) duy nhất trên toàn batch
        unique_queries: dict[tuple[str, str], None] = {}
        quiz_question_queries: list[list[tuple[Question, str]]] = []

        for quiz in request.quizzes_data:
            pairs: list[tuple[Question, str]] = []
            for question in quiz.questions:
                query = cls._build_question_query(question)
                if not query:
                    continue
                pairs.append((question, query))
                unique_queries[(quiz.course_name, query)] = None
            quiz_question_queries.append(pairs)

        # 2. Chạy Hybrid Search + Rerank song song có giới hạn Semaphore
        search_semaphore = asyncio.Semaphore(cls.MAX_SEARCH_CONCURRENCY)

        async def _search_one(course_name: str, query: str) -> tuple[tuple[str, str], list[Any]]:
            async with search_semaphore:
                try:
                    docs = await vector_db.search_with_rerank(
                        query=query,
                        k_return=cls.SEARCH_K_RETURN,
                        k_search=cls.SEARCH_K_SEARCH,
                        threshold=cls.RERANK_THRESHOLD,
                        metadata_filters={"course_name": course_name},
                        strict_filter=True,
                    )
                    return (course_name, query), (docs or [])
                except Exception as exc:
                    logger.warning(
                        "Search failed for course=%r query=%r: %s",
                        course_name,
                        query[:80],
                        exc,
                    )
                    return (course_name, query), []

        search_results_list = await asyncio.gather(
            *(_search_one(course_name, query) for course_name, query in unique_queries.keys())
        )
        valid_search_cache: dict[tuple[str, str], list[tuple[str, str, int, int, float, str]]] = {}
        for key, raw_docs in search_results_list:
            extracted_list = []
            for doc in raw_docs:
                extracted = cls._extract_doc_info(doc)
                if extracted is not None:
                    extracted_list.append(extracted)
            valid_search_cache[key] = extracted_list

        # 2b. Pass 2 — Fallback song ngữ có điều kiện (VI <-> EN) chỉ bằng 1 lần dịch batch
        bilingual_translated = 0
        bilingual_hits = 0
        if cls.BILINGUAL_SEARCH_MODE == "always":
            bilingual_candidate_keys = list(unique_queries.keys())[
                : cls.MAX_BILINGUAL_FALLBACK_QUERIES
            ]
        else:
            bilingual_candidate_keys = [
                key for key in unique_queries.keys() if not valid_search_cache.get(key)
            ][: cls.MAX_BILINGUAL_FALLBACK_QUERIES]

        queries_to_translate = list(
            dict.fromkeys(query for _, query in bilingual_candidate_keys)
        )
        if queries_to_translate:
            translation_map = await cls._translate_queries_batch(queries_to_translate)
            bilingual_translated = len(translation_map)

            pass2_keys_to_search: dict[tuple[str, str], None] = {}
            orig_to_translated_key: dict[tuple[str, str], tuple[str, str]] = {}

            for course_name, orig_query in bilingual_candidate_keys:
                translated_query = translation_map.get(orig_query)
                if not translated_query:
                    continue
                translated_key = (course_name, translated_query)
                orig_to_translated_key[(course_name, orig_query)] = translated_key
                if translated_key not in valid_search_cache:
                    pass2_keys_to_search[translated_key] = None

            if pass2_keys_to_search:
                pass2_results = await asyncio.gather(
                    *(
                        _search_one(course_name, t_query)
                        for course_name, t_query in pass2_keys_to_search.keys()
                    )
                )
                for t_key, raw_docs in pass2_results:
                    extracted_list = []
                    for doc in raw_docs:
                        extracted = cls._extract_doc_info(doc)
                        if extracted is not None:
                            extracted_list.append(extracted)
                    valid_search_cache[t_key] = extracted_list

            for orig_key, translated_key in orig_to_translated_key.items():
                pass2_docs = valid_search_cache.get(translated_key, [])
                if not pass2_docs:
                    continue
                pass1_docs = valid_search_cache.get(orig_key, [])
                if not pass1_docs:
                    valid_search_cache[orig_key] = pass2_docs
                    bilingual_hits += 1
                elif cls.BILINGUAL_SEARCH_MODE == "always":
                    # Chế độ always: gộp kết quả 2 ngôn ngữ, ưu tiên chunk điểm cao hơn
                    merged_by_chunk: dict[tuple[str, int, int], tuple[str, str, int, int, float, str]] = {}
                    for item in (*pass1_docs, *pass2_docs):
                        c_key = (item[0], item[2], item[3])
                        prev = merged_by_chunk.get(c_key)
                        if prev is None or item[4] > prev[4]:
                            merged_by_chunk[c_key] = item
                    ranked = sorted(merged_by_chunk.values(), key=lambda x: -x[4])
                    valid_search_cache[orig_key] = ranked[: cls.SEARCH_K_RETURN]
                    bilingual_hits += 1

        # 3. Tổng hợp tài liệu theo từng quiz & chuẩn bị gọi LLM song song (nếu có tài liệu)
        llm_semaphore = asyncio.Semaphore(cls.MAX_LLM_CONCURRENCY)
        results_by_index: list[QuizDocSuggestion | None] = [None] * len(request.quizzes_data)
        llm_tasks: list[tuple[int, Quiz, str, str, list[FileInfoItem]]] = []

        for idx, (quiz, question_pairs) in enumerate(zip(request.quizzes_data, quiz_question_queries)):
            seen_fileinfos: set[tuple[str, str, int]] = set()
            fileinfos_for_return: list[FileInfoItem] = []
            chunk_map: dict[tuple[str, int, int], dict[str, Any]] = {}
            qa_lines: list[str] = []
            qa_chars = 0
            matched_question_count = 0

            for question, query in question_pairs:
                valid_docs_for_q = valid_search_cache.get((quiz.course_name, query), [])
                if not valid_docs_for_q:
                    logger.debug(
                        "No documents matched for quiz_id=%s question=%r",
                        quiz.quiz_id,
                        question.question_content[:80],
                    )
                    continue

                matched_question_count += 1
                clean_q = cls._clean_text(question.question_content)[: cls.MAX_QUESTION_CHARS_IN_PROMPT]
                clean_ans = ", ".join(
                    a for a in (cls._clean_text(ans) for ans in question.answers) if a
                )[: cls.MAX_ANSWER_RESERVE_CHARS]
                qa_entry = f"Q{matched_question_count}: {clean_q}\nA: {clean_ans}\n"
                if qa_chars + len(qa_entry) <= cls.MAX_PROMPT_QA_CHARS:
                    qa_lines.append(qa_entry)
                    qa_chars += len(qa_entry)

                for filename, fileurl, page, start_index, score, content in valid_docs_for_q:
                    fileinfo_key = (filename, fileurl, page)
                    if fileinfo_key not in seen_fileinfos:
                        seen_fileinfos.add(fileinfo_key)
                        fileinfos_for_return.append(
                            FileInfoItem(
                                filename=filename,
                                fileurl=fileurl,
                                pagenumber=page,
                            )
                        )

                    chunk_key = (filename, page, start_index)
                    existing = chunk_map.get(chunk_key)
                    if existing is None:
                        chunk_map[chunk_key] = {
                            "filename": filename,
                            "page": page,
                            "start_index": start_index,
                            "content": content,
                            "hit_count": 1,
                            "best_score": score,
                        }
                    else:
                        existing["hit_count"] += 1
                        if score > existing["best_score"]:
                            existing["best_score"] = score

            fileinfos_for_return.sort(key=lambda item: (item.filename, item.pagenumber))

            if not fileinfos_for_return:
                logger.info(
                    "quiz_id=%s matched 0 documents across %d questions; skipping LLM.",
                    quiz.quiz_id,
                    len(question_pairs),
                )
                results_by_index[idx] = QuizDocSuggestion(
                    quiz_id=quiz.quiz_id,
                    content=cls._build_no_docs_html(quiz),
                    fileinfos=[],
                )
                continue

            question_answers = "\n".join(qa_lines)
            docs_json = cls._build_compact_docs_json(chunk_map)
            logger.debug(
                "quiz_id=%s prompt payload prepared (qa_chars=%d, docs_chars=%d, files=%d).",
                quiz.quiz_id,
                len(question_answers),
                len(docs_json),
                len(fileinfos_for_return),
            )
            llm_tasks.append((idx, quiz, question_answers, docs_json, fileinfos_for_return))

        # 4. Gọi LLM song song có cô lập lỗi từng quiz
        llm_failed = 0
        if llm_tasks:
            async def _run_llm_for_quiz(
                idx: int,
                quiz: Quiz,
                question_answers: str,
                docs_json: str,
                fileinfos: list[FileInfoItem],
            ) -> tuple[int, QuizDocSuggestion | None]:
                async with llm_semaphore:
                    try:
                        content = await cls.get_docs_suggestion(quiz, question_answers, docs_json)
                        return idx, QuizDocSuggestion(
                            quiz_id=quiz.quiz_id,
                            content=content,
                            fileinfos=fileinfos,
                        )
                    except Exception:
                        # Đã log lỗi trong get_docs_suggestion; bỏ qua quiz này để Moodle giữ '...' tự thử lại sau
                        return idx, None

            llm_outcomes = await asyncio.gather(
                *(
                    _run_llm_for_quiz(idx, quiz, qa, docs_json, fileinfos)
                    for idx, quiz, qa, docs_json, fileinfos in llm_tasks
                )
            )
            for idx, suggestion in llm_outcomes:
                if suggestion is None:
                    llm_failed += 1
                else:
                    results_by_index[idx] = suggestion

        docs_data = [item for item in results_by_index if item is not None]

        # Nếu tất cả quiz cần gọi LLM đều thất bại và không có kết quả nào để trả -> báo lỗi 500
        if llm_tasks and llm_failed == len(llm_tasks) and not docs_data:
            raise InternalServerError(
                message="Failed to get document suggestions",
                type="docs_suggest_error",
            )

        elapsed = time.perf_counter() - started_at
        logger.info(
            "docs_suggest finished in %.2fs (quizzes=%d, unique_queries=%d, bilingual_translated=%d, bilingual_hits=%d, returned=%d, llm_failed=%d).",
            elapsed,
            len(request.quizzes_data),
            len(unique_queries),
            bilingual_translated,
            bilingual_hits,
            len(docs_data),
            llm_failed,
        )
        return DocsSuggestResponse(docs_data=docs_data)
