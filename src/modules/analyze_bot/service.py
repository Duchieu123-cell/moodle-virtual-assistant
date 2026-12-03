import asyncio
import json
import logging

from langchain_groq import ChatGroq

from src.core.config import settings
from src.core.exception import InternalServerError
from src.modules.analyze_bot.analytics import (
    build_student_feature_vector,
    compute_course_kpis,
    compute_score_trend_slope,
    infer_course_type,
    rank_bottlenecks,
)
from src.modules.analyze_bot.prompt import (
    PROMPT_ANALYZE_COURSE_PROGRESS,
    PROMPT_ANALYZE_STUDENT_PROGRESS,
)
from src.modules.analyze_bot.risk_model.predictor import RiskPredictorSingleton
from src.modules.analyze_bot.schemas import (
    AnalyzeCourseRequest,
    AnalyzeStudentRequest,
    CourseInsightLLM,
    RecommendedDoc,
    RiskStudentOutput,
    StudentInsightLLM,
)
from src.modules.vector_database.vector_db import VectorDatabaseSingleton

logger = logging.getLogger(__name__)


class AnalyzeService:
    @staticmethod
    async def _lookup_recommended_docs(
        course_name: str, topics: list[str], max_docs: int = 4
    ) -> list[RecommendedDoc]:
        """Truy vấn VectorDatabase (strict_filter=True) để tìm trang PDF khớp chủ đề yếu."""
        clean_topics = []
        seen_q = set()
        for t in topics:
            q = (t or "").strip()
            if q and q.lower() not in seen_q:
                seen_q.add(q.lower())
                clean_topics.append(q)
            if len(clean_topics) >= 3:
                break

        if not clean_topics or not course_name:
            return []

        try:
            vector_db = VectorDatabaseSingleton.get()
            results = await asyncio.gather(
                *[
                    vector_db.search_with_rerank(
                        query=topic,
                        k_return=1,
                        k_search=10,
                        threshold=0.80,
                        metadata_filters={"course_name": course_name},
                        strict_filter=True,
                    )
                    for topic in clean_topics
                ],
                return_exceptions=True,
            )
        except Exception as e:
            logger.warning("RAG lookup skipped in AnalyzeService: %s", e)
            return []

        recommended: list[RecommendedDoc] = []
        seen_pages = set()
        for topic, res in zip(clean_topics, results):
            if isinstance(res, Exception) or not res:
                continue
            for doc in res:
                filename = str(doc.metadata.get("filename") or "").strip()
                fileurl = str(doc.metadata.get("fileurl") or "").strip()
                raw_page = doc.metadata.get("page")
                try:
                    page = int(raw_page) if raw_page is not None else 1
                except (TypeError, ValueError):
                    page = 1
                if not filename or (filename, page) in seen_pages:
                    continue
                seen_pages.add((filename, page))
                recommended.append(
                    RecommendedDoc(
                        filename=filename,
                        fileurl=fileurl,
                        pagenumber=page,
                        topic=topic,
                    )
                )
                if len(recommended) >= max_docs:
                    return recommended

        return recommended

    @staticmethod
    def _build_course_fallback_html(course_name: str, kpis, bottlenecks, risk_students) -> str:
        high_names = ", ".join(s.fullname for s in risk_students[:3] if s.risk_tier == "high")
        bn_names = ", ".join(b.name for b in bottlenecks[:2])
        parts = [
            f"<h6>Tổng quan tiến độ khóa học {course_name}</h6>",
            (
                f"<p>Điểm trung bình hiện tại đạt <strong>{kpis.mean_grade}%</strong> "
                f"(tỷ lệ đạt: <strong>{kpis.pass_rate}%</strong>), mức độ hoàn thành học liệu "
                f"<strong>{kpis.avg_completion}%</strong> và có <strong>{kpis.high_risk_count}</strong> "
                "học viên ở mức nguy cơ cao.</p>"
            ),
        ]
        if bn_names:
            parts.append(f"<p>Hoạt động cần lưu ý: <strong>{bn_names}</strong>.</p>")
        if high_names:
            parts.append(f"<p>Nhóm học viên cần ưu tiên hỗ trợ: <strong>{high_names}</strong>.</p>")
        return "".join(parts)

    @staticmethod
    def _build_student_fallback_html(student_name: str, risk_profile: dict) -> str:
        reasons = risk_profile.get("risk_reasons") or ["Tiến độ ổn định"]
        reasons_li = "".join(f"<li>{r}</li>" for r in reasons)
        return (
            f"<h6>Đánh giá học viên {student_name}</h6>"
            f"<p>Chỉ số rủi ro dự báo: <strong>{risk_profile['risk_score']}/100</strong> "
            f"(mức <strong>{risk_profile['risk_tier']}</strong>).</p>"
            f"<ul>{reasons_li}</ul>"
        )

    @staticmethod
    async def analyze_course(input: AnalyzeCourseRequest) -> dict:
        try:
            predictor = RiskPredictorSingleton.get()
            graded = [s.grade_percent for s in input.students if s.grade_percent is not None]
            class_mean = (
                sum(graded) / len(graded)
                if graded
                else (
                    input.statistics.good_percent * 85
                    + input.statistics.average_percent * 60
                    + input.statistics.poor_percent * 25
                )
                / 100.0
            )

            risk_students: list[RiskStudentOutput] = []
            for s in input.students:
                trend_slope = compute_score_trend_slope(s.recent_grade_points)
                features = build_student_feature_vector(
                    grade_percent=s.grade_percent,
                    completion_percent=s.completion_percent,
                    days_inactive=s.days_inactive,
                    never_accessed=s.never_accessed,
                    missed_count=s.missed_count,
                    late_count=s.late_count,
                    total_activities=s.total_activities,
                    class_mean_percent=class_mean,
                    trend_slope=trend_slope,
                )
                pred = predictor.predict(
                    features,
                    grade_percent=s.grade_percent,
                    completion_percent=s.completion_percent,
                    completion_tracking_enabled=input.completion_tracking_enabled,
                    days_inactive=s.days_inactive,
                    never_accessed=s.never_accessed,
                    missed_count=s.missed_count,
                    late_count=s.late_count,
                    total_activities=s.total_activities,
                    trend_slope=trend_slope,
                    peer_diff=(s.grade_percent - class_mean) if s.grade_percent is not None else -25.0,
                )
                risk_delta = (
                    pred["risk_score"] - s.previous_risk_score
                    if s.previous_risk_score is not None
                    else None
                )
                risk_students.append(
                    RiskStudentOutput(
                        user_id=s.user_id,
                        fullname=s.fullname,
                        grade_percent=s.grade_percent,
                        completion_percent=round(s.completion_percent, 1),
                        days_inactive=s.days_inactive,
                        never_accessed=s.never_accessed,
                        risk_score=pred["risk_score"],
                        risk_tier=pred["risk_tier"],
                        ml_probability=pred["ml_probability"],
                        risk_reasons=pred["risk_reasons"],
                        risk_delta=risk_delta,
                    )
                )

            risk_students.sort(key=lambda r: (-r.risk_score, r.grade_percent if r.grade_percent is not None else -1.0))
            high_risk_count = sum(1 for r in risk_students if r.risk_tier == "high")

            kpis = compute_course_kpis(
                input.students,
                input.statistics,
                previous_snapshot=input.previous_snapshot,
                high_risk_count=high_risk_count,
            )
            bottlenecks = rank_bottlenecks(input.activities, top_k=3)
            course_type = infer_course_type(
                input.course_name, [a.name for a in input.activities]
            )

            recommended_docs = await AnalyzeService._lookup_recommended_docs(
                input.course_name,
                [b.name for b in bottlenecks],
                max_docs=4,
            )

            llm = ChatGroq(
                model_name="openai/gpt-oss-120b",
                temperature=0.2,
                groq_api_key=settings.GROQ_API_KEY,
                max_retries=2,
            ).with_structured_output(CourseInsightLLM, method="json_mode")

            summary_html = ""
            try:
                insight = await (PROMPT_ANALYZE_COURSE_PROGRESS | llm).ainvoke(
                    {
                        "course_name": input.course_name,
                        "course_type": course_type,
                        "kpis_json": kpis.model_dump_json(indent=2),
                        "overall_statistics": input.statistics.model_dump_json(indent=2),
                        "bottlenecks_json": json.dumps(
                            [b.model_dump() for b in bottlenecks], ensure_ascii=False, indent=2
                        ),
                        "risk_students_json": json.dumps(
                            [r.model_dump() for r in risk_students[:8]],
                            ensure_ascii=False,
                            indent=2,
                        ),
                        "recommended_docs_json": json.dumps(
                            [d.model_dump() for d in recommended_docs],
                            ensure_ascii=False,
                            indent=2,
                        ),
                    }
                )
                if insight and insight.summary_html:
                    summary_html = insight.summary_html.strip()
            except Exception as llm_err:
                logger.warning("Course insight LLM fallback used: %s", llm_err)

            if not summary_html:
                summary_html = AnalyzeService._build_course_fallback_html(
                    input.course_name, kpis, bottlenecks, risk_students
                )

            return {
                "response": summary_html,
                "kpis": kpis.model_dump(),
                "bottlenecks": [b.model_dump() for b in bottlenecks],
                "risk_students": [r.model_dump() for r in risk_students],
                "recommended_docs": [d.model_dump() for d in recommended_docs],
                "trend_history": [p.model_dump() for p in input.snapshot_history],
            }

        except Exception as e:
            raise InternalServerError(
                message=str(e),
                type="analyze_course_error",
            )

    @staticmethod
    async def analyze_student(input: AnalyzeStudentRequest) -> dict:
        try:
            predictor = RiskPredictorSingleton.get()
            all_items = [*input.quizzes, *input.assignments]
            total_activities = len(all_items)

            if input.missed_count is not None:
                missed_count = input.missed_count
            else:
                missed_count = sum(
                    1
                    for item in all_items
                    if item.timeliness == "missed" or "bỏ lỡ" in item.status.lower()
                )

            if input.late_count is not None:
                late_count = input.late_count
            else:
                late_count = sum(1 for item in all_items if item.timeliness == "late")

            # Tính điểm trung bình học viên nếu payload chưa cung cấp sẵn
            effective_grade = input.grade_percent
            if effective_grade is None:
                item_percents = [item.percent for item in all_items if item.percent is not None]
                if item_percents:
                    effective_grade = round(sum(item_percents) / len(item_percents), 2)

            # Tính độ dốc xu hướng từ snapshot lịch sử hoặc chuỗi điểm hoạt động theo thời gian
            snap_grades = [
                p.grade_percent for p in input.previous_snapshots if p.grade_percent is not None
            ]
            if effective_grade is not None and snap_grades:
                trend_points = [*snap_grades, effective_grade]
            else:
                timed_scores = sorted(
                    (
                        (item.timestamp or idx, item.percent)
                        for idx, item in enumerate(all_items)
                        if item.percent is not None
                    ),
                    key=lambda x: x[0],
                )
                trend_points = [score for _, score in timed_scores]

            trend_slope = compute_score_trend_slope(trend_points)
            class_mean = (
                input.course_avg_percent if input.course_avg_percent is not None else 65.0
            )
            peer_diff = (
                round(effective_grade - class_mean, 2) if effective_grade is not None else -25.0
            )

            features = build_student_feature_vector(
                grade_percent=effective_grade,
                completion_percent=input.completion_percent,
                days_inactive=input.days_inactive,
                never_accessed=input.never_accessed,
                missed_count=missed_count,
                late_count=late_count,
                total_activities=total_activities,
                class_mean_percent=class_mean,
                trend_slope=trend_slope,
            )
            risk_profile = predictor.predict(
                features,
                grade_percent=effective_grade,
                completion_percent=input.completion_percent,
                completion_tracking_enabled=input.completion_tracking_enabled,
                days_inactive=input.days_inactive,
                never_accessed=input.never_accessed,
                missed_count=missed_count,
                late_count=late_count,
                total_activities=total_activities,
                trend_slope=trend_slope,
                peer_diff=peer_diff,
            )
            risk_profile["grade_percent"] = effective_grade
            risk_profile["class_avg_percent"] = input.course_avg_percent
            risk_profile["completion_percent"] = round(input.completion_percent, 1)
            risk_profile["days_inactive"] = input.days_inactive
            risk_profile["never_accessed"] = input.never_accessed
            risk_profile["trend_slope"] = trend_slope

            # Thu thập chủ đề yếu (câu hỏi sai hoặc quiz/assign điểm thấp/bỏ lỡ) để tra cứu RAG PDF
            weak_topics: list[str] = []
            for item in all_items:
                weak_topics.extend(item.wrong_topics)
                if (
                    (item.percent is not None and item.percent < 65.0)
                    or item.timeliness == "missed"
                    or "bỏ lỡ" in item.status.lower()
                ):
                    weak_topics.append(item.name)

            recommended_docs = await AnalyzeService._lookup_recommended_docs(
                input.course_name, weak_topics, max_docs=4
            )

            llm = ChatGroq(
                model_name="openai/gpt-oss-120b",
                temperature=0.4,
                groq_api_key=settings.GROQ_API_KEY,
                max_retries=2,
            ).with_structured_output(StudentInsightLLM, method="json_mode")

            summary_html = ""
            try:
                insight = await (PROMPT_ANALYZE_STUDENT_PROGRESS | llm).ainvoke(
                    {
                        "course_name": input.course_name,
                        "course_type": input.course_type,
                        "risk_profile_json": json.dumps(
                            risk_profile, ensure_ascii=False, indent=2
                        ),
                        "progress_data": input.model_dump_json(
                            indent=2, exclude={"course_name", "previous_snapshots"}
                        ),
                        "trend_json": json.dumps(
                            [p.model_dump() for p in input.previous_snapshots],
                            ensure_ascii=False,
                            indent=2,
                        ),
                        "recommended_docs_json": json.dumps(
                            [d.model_dump() for d in recommended_docs],
                            ensure_ascii=False,
                            indent=2,
                        ),
                    }
                )
                if insight and insight.summary_html:
                    summary_html = insight.summary_html.strip()
            except Exception as llm_err:
                logger.warning("Student insight LLM fallback used: %s", llm_err)

            if not summary_html:
                summary_html = AnalyzeService._build_student_fallback_html(
                    input.student_name, risk_profile
                )

            return {
                "response": summary_html,
                "risk_profile": risk_profile,
                "recommended_docs": [d.model_dump() for d in recommended_docs],
                "trend_history": [p.model_dump() for p in input.previous_snapshots],
            }

        except Exception as e:
            raise InternalServerError(
                message=str(e),
                type="analyze_student_error",
            )
