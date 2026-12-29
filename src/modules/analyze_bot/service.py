import asyncio
from dataclasses import dataclass
import html
import json
import logging
from typing import Any

from src.core.config import settings
from src.core.exception import AppException, InternalServerError
from src.core.llm import get_groq_llm
from src.core.text_utils import safe_int
from src.modules.analyze_bot.analytics import (
    StudentRiskSignals,
    build_student_feature_vector,
    compute_course_kpis,
    compute_score_trend_slope,
    estimate_legacy_mean_grade,
    infer_evaluation_scope,
    is_legacy_all_no_grade,
    rank_bottlenecks,
)
from src.modules.analyze_bot.constants import (
    DEFAULT_BOTTLENECK_TOP_K,
    LLM_COURSE_TEMPERATURE,
    LLM_MAX_RETRIES,
    LLM_MAX_RISK_STUDENTS_CONTEXT,
    LLM_STUDENT_TEMPERATURE,
    RAG_K_RETURN,
    RAG_K_SEARCH,
    RAG_MAX_DOCS,
    RAG_MAX_TOPICS,
    RAG_RERANK_THRESHOLD,
    WEAK_TOPIC_GRADE_THRESHOLD,
)
from src.modules.analyze_bot.prompt import (
    PROMPT_ANALYZE_COURSE_PROGRESS,
    PROMPT_ANALYZE_STUDENT_PROGRESS,
)
from src.modules.analyze_bot.risk_model.predictor import (
    RiskPredictor,
    RiskPredictorSingleton,
)
from src.modules.analyze_bot.schemas import (
    AnalyzeCourseRequest,
    AnalyzeCourseResponse,
    AnalyzeStudentRequest,
    AnalyzeStudentResponse,
    BottleneckActivity,
    CourseInsightLLM,
    CourseKPIs,
    EvaluationScope,
    Info,
    RecommendedDoc,
    RiskStudentOutput,
    StudentInsightLLM,
    StudentRiskProfile,
)
from src.modules.vector_database.vector_db import VectorDatabaseSingleton

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _StudentActivitySummary:
    total_activities: int
    due_activities: int | None
    graded_activities_count: int
    submitted_ungraded_count: int
    missed_count: int
    late_count: int
    effective_grade: float | None
    trend_slope: float
    has_graded_items: bool


class AnalyzeService:
    @staticmethod
    def _score_student_risk(
        predictor: RiskPredictor,
        signals: StudentRiskSignals,
    ) -> dict[str, Any]:
        """Dựng vector 8 đặc trưng chuẩn hóa (nhận thức thời gian) và dự báo điểm rủi ro."""
        features = build_student_feature_vector(signals)
        return predictor.predict(features, signals=signals)

    @staticmethod
    async def _lookup_recommended_docs(
        course_name: str,
        topics: list[str],
        max_docs: int = RAG_MAX_DOCS,
    ) -> list[RecommendedDoc]:
        """Truy vấn VectorDatabase (strict_filter=True) để tìm trang PDF khớp chủ đề yếu."""
        clean_topics: list[str] = []
        seen_q: set[str] = set()
        for t in topics:
            q = (t or "").strip()
            if q and q.lower() not in seen_q:
                seen_q.add(q.lower())
                clean_topics.append(q)
            if len(clean_topics) >= RAG_MAX_TOPICS:
                break

        if not clean_topics or not course_name:
            return []

        try:
            vector_db = VectorDatabaseSingleton.get()
            results = await asyncio.gather(
                *[
                    vector_db.search_with_rerank(
                        query=topic,
                        k_return=RAG_K_RETURN,
                        k_search=RAG_K_SEARCH,
                        threshold=RAG_RERANK_THRESHOLD,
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
        seen_pages: set[tuple[str, int]] = set()
        for topic, res in zip(clean_topics, results):
            if isinstance(res, Exception) or not res:
                continue
            for doc in res:
                filename = str(doc.metadata.get("filename") or "").strip()
                fileurl = str(doc.metadata.get("fileurl") or "").strip()
                page = safe_int(doc.metadata.get("page"), default=1)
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
    async def _invoke_insight_llm(
        prompt_template: Any,
        output_schema: type[CourseInsightLLM] | type[StudentInsightLLM],
        payload: dict[str, str],
        *,
        temperature: float,
        context_label: str,
    ) -> str:
        """Gọi ChatGroq structured JSON output để sinh nhận xét HTML; trả chuỗi rỗng khi lỗi."""
        llm = get_groq_llm(
            settings.LLM_STRONG_MODEL,
            temperature=temperature,
            max_retries=LLM_MAX_RETRIES,
        ).with_structured_output(output_schema, method="json_mode")

        try:
            insight = await (prompt_template | llm).ainvoke(payload)
            if insight and insight.summary_html:
                return insight.summary_html.strip()
        except Exception as llm_err:
            logger.warning("%s insight LLM fallback used: %s", context_label, llm_err)
        return ""

    @staticmethod
    def _build_course_fallback_html(
        course_name: str,
        kpis: CourseKPIs,
        bottlenecks: list[BottleneckActivity],
        risk_students: list[RiskStudentOutput],
        evaluation_scope: EvaluationScope | None = None,
    ) -> str:
        safe_course = html.escape(course_name)
        high_names = ", ".join(
            html.escape(s.fullname)
            for s in risk_students[:3]
            if s.risk_tier == "high"
        )
        bn_names = ", ".join(html.escape(b.name) for b in bottlenecks[:2])
        parts = [f"<h6>Tổng quan tiến độ khóa học {safe_course}</h6>"]

        if not kpis.has_graded_data:
            scope_note = ""
            if evaluation_scope is not None and evaluation_scope.total_activities > 0:
                open_total = (
                    evaluation_scope.open_activities
                    + evaluation_scope.due_soon_activities
                )
                scope_note = (
                    f" ({evaluation_scope.due_activities}/{evaluation_scope.total_activities} "
                    f"hoạt động đã đến hạn, {open_total} "
                    f"đang mở, {evaluation_scope.upcoming_activities} chưa mở)"
                )
            parts.append(
                f"<p>Khóa học hiện chưa có hoạt động đến hạn được chấm điểm{scope_note}. "
                f"Đánh giá tập trung vào mức độ truy cập khóa học: có <strong>{kpis.inactive_7d_count}</strong> "
                f"học viên vắng mặt &ge; 7 ngày và <strong>{kpis.high_risk_count}</strong> học viên nguy cơ cao.</p>"
            )
        else:
            comp_text = (
                f"mức độ hoàn thành theo tiến độ đến hạn đạt <strong>{kpis.avg_completion}%</strong>"
                if kpis.has_completion_baseline
                else "chưa có mốc hoàn thành bắt buộc"
            )
            parts.append(
                f"<p>Điểm trung bình tích lũy đến hạn đạt <strong>{kpis.mean_grade}%</strong> "
                f"(tỷ lệ đạt: <strong>{kpis.pass_rate}%</strong>), {comp_text} và có "
                f"<strong>{kpis.high_risk_count}</strong> học viên ở mức nguy cơ cao.</p>"
            )

        if bn_names:
            parts.append(f"<p>Hoạt động cần lưu ý: <strong>{bn_names}</strong>.</p>")
        if high_names:
            parts.append(
                f"<p>Nhóm học viên cần ưu tiên hỗ trợ: <strong>{high_names}</strong>.</p>"
            )
        return "".join(parts)

    @staticmethod
    def _build_student_fallback_html(
        student_name: str, risk_profile: StudentRiskProfile
    ) -> str:
        safe_name = html.escape(student_name)
        reasons = list(risk_profile.risk_reasons)
        if not reasons:
            if risk_profile.evaluation_basis == "engagement_only":
                if risk_profile.submitted_ungraded_count > 0:
                    reasons = [
                        "Đã nộp bài đến hạn và đang chờ chấm điểm; mức độ tương tác ổn định"
                    ]
                else:
                    reasons = [
                        "Chưa có hoạt động đến hạn để chấm điểm; mức độ tương tác ổn định"
                    ]
            else:
                reasons = ["Tiến độ ổn định theo các hoạt động đã đến hạn"]

        reasons_li = "".join(f"<li>{html.escape(r)}</li>" for r in reasons)
        return (
            f"<h6>Đánh giá học viên {safe_name}</h6>"
            f"<p>Chỉ số rủi ro dự báo: <strong>{risk_profile.risk_score}/100</strong> "
            f"(mức <strong>{risk_profile.risk_tier}</strong>).</p>"
            f"<ul>{reasons_li}</ul>"
        )

    @classmethod
    def _evaluate_course_students(
        cls,
        predictor: RiskPredictor,
        request: AnalyzeCourseRequest,
        evaluation_scope: EvaluationScope,
        class_mean: float,
    ) -> list[RiskStudentOutput]:
        has_temporal_activity_info = (
            request.evaluation_scope is not None
            or any(a.time_status != "closed" for a in request.activities)
        )

        risk_students: list[RiskStudentOutput] = []
        for s in request.students:
            effective_due = s.due_activities
            if effective_due is None and has_temporal_activity_info:
                effective_due = evaluation_scope.due_activities

            signals = StudentRiskSignals(
                grade_percent=s.grade_percent,
                completion_percent=s.completion_percent,
                completion_tracking_enabled=request.completion_tracking_enabled,
                days_inactive=s.days_inactive,
                never_accessed=s.never_accessed,
                missed_count=s.missed_count,
                late_count=s.late_count,
                total_activities=s.total_activities,
                class_mean_percent=class_mean,
                trend_slope=compute_score_trend_slope(s.recent_grade_points),
                due_activities=effective_due,
                graded_activities_count=s.graded_activities_count,
                submitted_ungraded_count=s.submitted_ungraded_count,
                has_completion_baseline=s.has_completion_baseline,
                in_grace_period=s.in_grace_period,
            )
            pred = cls._score_student_risk(predictor, signals)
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
                    evaluation_basis=pred["evaluation_basis"],
                    risk_reasons=pred["risk_reasons"],
                    risk_delta=risk_delta,
                )
            )

        risk_students.sort(
            key=lambda r: (
                -r.risk_score,
                r.grade_percent if r.grade_percent is not None else -1.0,
            )
        )
        return risk_students

    @staticmethod
    def _summarize_student_activities(
        request: AnalyzeStudentRequest, all_items: list[Info]
    ) -> _StudentActivitySummary:
        total_activities = len(all_items)
        due_items = [item for item in all_items if item.time_status == "closed"]
        graded_items = [item for item in all_items if item.percent is not None]
        has_temporal_info = (
            request.due_activities is not None
            or request.evaluation_scope is not None
            or any(item.time_status != "closed" for item in all_items)
        )

        if request.due_activities is not None:
            due_activities: int | None = request.due_activities
        elif request.evaluation_scope is not None:
            due_activities = request.evaluation_scope.due_activities
        elif has_temporal_info:
            due_activities = len(due_items)
        else:
            due_activities = None

        submitted_ungraded_count = request.submitted_ungraded_count or sum(
            1 for item in all_items if item.timeliness == "submitted_ungraded"
        )
        missed_count = (
            request.missed_count
            if request.missed_count is not None
            else sum(
                1
                for item in all_items
                if item.timeliness == "missed" or "bỏ lỡ" in item.status.lower()
            )
        )
        late_count = (
            request.late_count
            if request.late_count is not None
            else sum(1 for item in all_items if item.timeliness == "late")
        )

        effective_grade = request.grade_percent
        if effective_grade is None and graded_items:
            item_percents = [
                item.percent for item in graded_items if item.percent is not None
            ]
            if item_percents:
                effective_grade = round(sum(item_percents) / len(item_percents), 2)

        graded_activities_count = (
            request.graded_activities_count
            if request.graded_activities_count is not None
            else len(graded_items)
        )

        snap_grades = [
            p.grade_percent
            for p in request.previous_snapshots
            if p.grade_percent is not None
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

        return _StudentActivitySummary(
            total_activities=total_activities,
            due_activities=due_activities,
            graded_activities_count=graded_activities_count,
            submitted_ungraded_count=submitted_ungraded_count,
            missed_count=missed_count,
            late_count=late_count,
            effective_grade=effective_grade,
            trend_slope=compute_score_trend_slope(trend_points),
            has_graded_items=bool(graded_items),
        )

    @staticmethod
    def _extract_student_weak_topics(items: list[Info]) -> list[str]:
        """Thu thập chủ đề yếu CHỈ từ bài đã làm sai / điểm thấp hoặc bài quá hạn bị bỏ lỡ."""
        weak_topics: list[str] = []
        for item in items:
            weak_topics.extend(item.wrong_topics)
            is_low_score = (
                item.percent is not None and item.percent < WEAK_TOPIC_GRADE_THRESHOLD
            )
            is_closed_missed = item.time_status == "closed" and (
                item.timeliness == "missed" or "bỏ lỡ" in item.status.lower()
            )
            if is_low_score or is_closed_missed:
                weak_topics.append(item.name)
        return weak_topics

    @staticmethod
    def _partition_student_activities_for_llm(
        items: list[Info],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Tách bạch hoạt động đã đánh giá vs hoạt động chưa mở/đang mở chưa làm cho LLM."""
        evaluated: list[dict[str, Any]] = []
        not_due_unattempted: list[dict[str, Any]] = []
        for item in items:
            is_evaluated = (
                item.time_status == "closed"
                or item.percent is not None
                or item.timeliness in ("on_time", "late", "missed", "submitted_ungraded")
            )
            if is_evaluated:
                evaluated.append(item.model_dump())
            else:
                not_due_unattempted.append(
                    {
                        "name": item.name,
                        "activity_type": item.activity_type,
                        "time_status": item.time_status,
                        "status": item.status,
                        "due_time": item.due_time,
                    }
                )
        return evaluated, not_due_unattempted

    @classmethod
    async def analyze_course(cls, request: AnalyzeCourseRequest) -> dict[str, Any]:
        try:
            predictor = RiskPredictorSingleton.get()
            graded = [
                s.grade_percent for s in request.students if s.grade_percent is not None
            ]
            has_graded_data = bool(graded) or (
                not request.students and not is_legacy_all_no_grade(request.statistics)
            )
            has_completion_baseline = (
                any(s.has_completion_baseline for s in request.students)
                if request.students
                else True
            )

            evaluation_scope = infer_evaluation_scope(
                request.activities,
                has_graded_data=has_graded_data,
                has_completion_baseline=has_completion_baseline,
                existing_scope=request.evaluation_scope,
            )

            if graded:
                class_mean = sum(graded) / len(graded)
            elif request.students:
                class_mean = 0.0
            else:
                class_mean = estimate_legacy_mean_grade(request.statistics)

            risk_students = cls._evaluate_course_students(
                predictor, request, evaluation_scope, class_mean
            )
            high_risk_count = sum(1 for r in risk_students if r.risk_tier == "high")

            kpis = compute_course_kpis(
                request.students,
                request.statistics,
                previous_snapshot=request.previous_snapshot,
                high_risk_count=high_risk_count,
                evaluation_scope=evaluation_scope,
            )
            bottlenecks = rank_bottlenecks(
                request.activities,
                top_k=DEFAULT_BOTTLENECK_TOP_K,
                total_students=request.statistics.total_students or None,
            )
            recommended_docs = await cls._lookup_recommended_docs(
                request.course_name,
                [b.name for b in bottlenecks],
                max_docs=RAG_MAX_DOCS,
            )

            summary_html = await cls._invoke_insight_llm(
                PROMPT_ANALYZE_COURSE_PROGRESS,
                CourseInsightLLM,
                {
                    "course_name": request.course_name,
                    "evaluation_scope_json": evaluation_scope.model_dump_json(indent=2),
                    "kpis_json": kpis.model_dump_json(indent=2),
                    "overall_statistics": request.statistics.model_dump_json(indent=2),
                    "bottlenecks_json": json.dumps(
                        [b.model_dump() for b in bottlenecks],
                        ensure_ascii=False,
                        indent=2,
                    ),
                    "risk_students_json": json.dumps(
                        [
                            r.model_dump()
                            for r in risk_students[:LLM_MAX_RISK_STUDENTS_CONTEXT]
                        ],
                        ensure_ascii=False,
                        indent=2,
                    ),
                    "recommended_docs_json": json.dumps(
                        [d.model_dump() for d in recommended_docs],
                        ensure_ascii=False,
                        indent=2,
                    ),
                },
                temperature=LLM_COURSE_TEMPERATURE,
                context_label="Course",
            )
            if not summary_html:
                summary_html = cls._build_course_fallback_html(
                    request.course_name,
                    kpis,
                    bottlenecks,
                    risk_students,
                    evaluation_scope=evaluation_scope,
                )

            return AnalyzeCourseResponse(
                response=summary_html,
                kpis=kpis,
                bottlenecks=bottlenecks,
                risk_students=risk_students,
                recommended_docs=recommended_docs,
                trend_history=request.snapshot_history,
                evaluation_scope=evaluation_scope,
            ).model_dump()

        except AppException:
            raise
        except Exception as e:
            logger.exception("Failed to analyze course '%s'", request.course_name)
            raise InternalServerError(
                message=str(e),
                type="analyze_course_error",
            ) from e

    @classmethod
    async def analyze_student(cls, request: AnalyzeStudentRequest) -> dict[str, Any]:
        try:
            predictor = RiskPredictorSingleton.get()
            all_items = [*request.quizzes, *request.assignments]
            summary = cls._summarize_student_activities(request, all_items)

            evaluation_scope = infer_evaluation_scope(
                all_items,
                has_graded_data=(
                    summary.effective_grade is not None or summary.has_graded_items
                ),
                has_completion_baseline=request.has_completion_baseline,
                existing_scope=request.evaluation_scope,
            )

            class_mean = (
                request.course_avg_percent
                if request.course_avg_percent is not None
                else 0.0
            )
            signals = StudentRiskSignals(
                grade_percent=summary.effective_grade,
                completion_percent=request.completion_percent,
                completion_tracking_enabled=request.completion_tracking_enabled,
                days_inactive=request.days_inactive,
                never_accessed=request.never_accessed,
                missed_count=summary.missed_count,
                late_count=summary.late_count,
                total_activities=summary.total_activities,
                class_mean_percent=class_mean,
                trend_slope=summary.trend_slope,
                due_activities=summary.due_activities,
                graded_activities_count=summary.graded_activities_count,
                submitted_ungraded_count=summary.submitted_ungraded_count,
                has_completion_baseline=request.has_completion_baseline,
                in_grace_period=request.in_grace_period,
            )
            pred = cls._score_student_risk(predictor, signals)

            risk_profile = StudentRiskProfile(
                risk_score=pred["risk_score"],
                risk_tier=pred["risk_tier"],
                ml_probability=pred["ml_probability"],
                evaluation_basis=pred["evaluation_basis"],
                risk_reasons=pred["risk_reasons"],
                grade_percent=summary.effective_grade,
                class_avg_percent=request.course_avg_percent,
                completion_percent=round(request.completion_percent, 1),
                overall_completion_percent=(
                    round(request.overall_completion_percent, 1)
                    if request.overall_completion_percent is not None
                    else None
                ),
                has_completion_baseline=request.has_completion_baseline,
                days_inactive=request.days_inactive,
                never_accessed=request.never_accessed,
                in_grace_period=request.in_grace_period,
                trend_slope=summary.trend_slope,
                due_activities=(
                    summary.due_activities
                    if summary.due_activities is not None
                    else summary.total_activities
                ),
                submitted_ungraded_count=summary.submitted_ungraded_count,
            )

            weak_topics = cls._extract_student_weak_topics(all_items)
            recommended_docs = await cls._lookup_recommended_docs(
                request.course_name, weak_topics, max_docs=RAG_MAX_DOCS
            )

            evaluated_activities, not_due_activities = (
                cls._partition_student_activities_for_llm(all_items)
            )
            llm_progress_payload = {
                "student_name": request.student_name,
                "grade_percent": summary.effective_grade,
                "course_avg_percent": request.course_avg_percent,
                "completion_percent": round(request.completion_percent, 1),
                "overall_completion_percent": request.overall_completion_percent,
                "has_completion_baseline": request.has_completion_baseline,
                "days_inactive": request.days_inactive,
                "never_accessed": request.never_accessed,
                "in_grace_period": request.in_grace_period,
                "missed_count": summary.missed_count,
                "late_count": summary.late_count,
                "submitted_ungraded_count": summary.submitted_ungraded_count,
                "evaluated_activities": evaluated_activities,
                "upcoming_or_open_not_due_activities": not_due_activities,
            }

            summary_html = await cls._invoke_insight_llm(
                PROMPT_ANALYZE_STUDENT_PROGRESS,
                StudentInsightLLM,
                {
                    "course_name": request.course_name,
                    "evaluation_scope_json": evaluation_scope.model_dump_json(indent=2),
                    "risk_profile_json": risk_profile.model_dump_json(indent=2),
                    "progress_data": json.dumps(
                        llm_progress_payload, ensure_ascii=False, indent=2
                    ),
                    "trend_json": json.dumps(
                        [p.model_dump() for p in request.previous_snapshots],
                        ensure_ascii=False,
                        indent=2,
                    ),
                    "recommended_docs_json": json.dumps(
                        [d.model_dump() for d in recommended_docs],
                        ensure_ascii=False,
                        indent=2,
                    ),
                },
                temperature=LLM_STUDENT_TEMPERATURE,
                context_label="Student",
            )
            if not summary_html:
                summary_html = cls._build_student_fallback_html(
                    request.student_name, risk_profile
                )

            return AnalyzeStudentResponse(
                response=summary_html,
                risk_profile=risk_profile,
                recommended_docs=recommended_docs,
                trend_history=request.previous_snapshots,
                evaluation_scope=evaluation_scope,
            ).model_dump()

        except AppException:
            raise
        except Exception as e:
            logger.exception(
                "Failed to analyze student '%s' in course '%s'",
                request.student_name,
                request.course_name,
            )
            raise InternalServerError(
                message=str(e),
                type="analyze_student_error",
            ) from e
