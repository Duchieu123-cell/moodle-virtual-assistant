from typing import Literal

from pydantic import BaseModel, Field

# ===============================================================
# TYPE ALIASES
# ===============================================================
ActivityType = Literal["quiz", "assign"]
ActivityTimeStatus = Literal["upcoming", "open", "due_soon", "closed", "no_deadline"]
EvaluationBasis = Literal["full", "early_graded", "engagement_only"]
AssessmentMaturity = Literal[
    "pre_start", "no_due_activities", "early", "mid", "mature"
]
RiskTier = Literal["high", "medium", "low"]


# ===============================================================
# SHARED DOMAIN MODELS
# ===============================================================
class EvaluationScope(BaseModel):
    evaluated_at: int | None = None
    course_startdate: int | None = None
    course_enddate: int | None = None
    course_elapsed_percent: float | None = None
    total_activities: int = 0
    due_activities: int = 0
    open_activities: int = 0
    due_soon_activities: int = 0
    upcoming_activities: int = 0
    no_deadline_activities: int = 0
    has_graded_data: bool = False
    has_completion_baseline: bool = True
    assessment_maturity: AssessmentMaturity = "mature"


class Info(BaseModel):
    name: str
    status: str  # Tương thích ngược: điểm cao nhất/chưa làm/bỏ lỡ
    activity_type: ActivityType = "quiz"
    time_status: ActivityTimeStatus = "closed"
    open_time: int | None = None
    due_time: int | None = None
    score: float | None = None
    max_grade: float | None = None
    percent: float | None = None
    class_avg_percent: float | None = None
    attempts: int = 0
    timeliness: str = "pending"  # on_time | late | missed | submitted_ungraded | open | upcoming | pending
    timestamp: int | None = None
    wrong_topics: list[str] = Field(default_factory=list)


class StudentSnapshotPoint(BaseModel):
    grade_percent: float | None = None
    completion_percent: float = 0.0
    risk_score: int = 0
    risk_tier: str = "low"
    timecreated: int = 0


class Stats(BaseModel):
    total_students: int
    good: int
    average: int
    poor: int
    good_percent: float
    average_percent: float
    poor_percent: float
    no_grade: int = 0
    no_grade_percent: float = 0.0


class Student(BaseModel):
    fullname: str
    course_completion_percentage: float


class CourseStudentMetric(BaseModel):
    user_id: int
    fullname: str
    grade_percent: float | None = None
    completion_percent: float = 0.0
    overall_completion_percent: float | None = None
    has_completion_baseline: bool = True
    days_inactive: int = 0
    never_accessed: bool = False
    in_grace_period: bool = False
    missed_count: int = 0
    late_count: int = 0
    total_activities: int = 0
    due_activities: int | None = None
    graded_activities_count: int | None = None
    submitted_ungraded_count: int = 0
    recent_grade_points: list[float] = Field(default_factory=list)
    previous_risk_score: int | None = None


class ActivityStat(BaseModel):
    name: str
    activity_type: ActivityType = "quiz"
    course_module_id: int = 0
    time_status: ActivityTimeStatus = "closed"
    open_time: int | None = None
    due_time: int | None = None
    avg_percent: float | None = None
    submission_rate: float = 0.0
    pass_rate: float | None = None
    missed_count: int = 0
    late_count: int = 0
    graded_count: int | None = None
    eligible_students_count: int | None = None


class CourseSnapshotPoint(BaseModel):
    mean_grade: float
    median_grade: float = 0.0
    avg_completion: float = 0.0
    high_risk_count: int = 0
    total_students: int = 0
    timecreated: int = 0


# ===============================================================
# REQUEST SCHEMAS
# ===============================================================
class AnalyzeStudentRequest(BaseModel):
    student_name: str
    course_name: str
    quizzes: list[Info] = Field(default_factory=list)
    assignments: list[Info] = Field(default_factory=list)
    grade_percent: float | None = None
    completion_percent: float = 0.0
    completion_tracking_enabled: bool = True
    days_inactive: int = 0
    never_accessed: bool = False
    course_avg_percent: float | None = None
    missed_count: int | None = None
    late_count: int | None = None
    due_activities: int | None = None
    graded_activities_count: int | None = None
    submitted_ungraded_count: int = 0
    overall_completion_percent: float | None = None
    has_completion_baseline: bool = True
    in_grace_period: bool = False
    evaluation_scope: EvaluationScope | None = None
    previous_snapshots: list[StudentSnapshotPoint] = Field(default_factory=list)


class AnalyzeCourseRequest(BaseModel):
    course_name: str
    statistics: Stats
    top_performing: list[Student] = Field(default_factory=list)
    at_risk: list[Student] = Field(default_factory=list)
    students: list[CourseStudentMetric] = Field(default_factory=list)
    activities: list[ActivityStat] = Field(default_factory=list)
    completion_tracking_enabled: bool = True
    evaluation_scope: EvaluationScope | None = None
    previous_snapshot: CourseSnapshotPoint | None = None
    snapshot_history: list[CourseSnapshotPoint] = Field(default_factory=list)


# ===============================================================
# STRUCTURED OUTPUT SCHEMAS (LLM & API RESPONSE)
# ===============================================================
class CourseKPIs(BaseModel):
    total_students: int
    mean_grade: float
    median_grade: float
    std_dev: float
    pass_rate: float
    avg_completion: float
    inactive_7d_count: int
    no_grade_count: int
    high_risk_count: int
    due_activities: int = 0
    total_activities: int = 0
    has_graded_data: bool = True
    has_completion_baseline: bool = True
    mean_grade_delta: float | None = None
    avg_completion_delta: float | None = None
    high_risk_delta: int | None = None


class BottleneckActivity(BaseModel):
    name: str
    activity_type: ActivityType
    course_module_id: int
    time_status: ActivityTimeStatus = "closed"
    avg_percent: float | None = None
    submission_rate: float
    pass_rate: float | None = None
    missed_count: int
    late_count: int
    reason: str


class RiskStudentOutput(BaseModel):
    user_id: int
    fullname: str
    grade_percent: float | None = None
    completion_percent: float
    days_inactive: int
    never_accessed: bool = False
    risk_score: int
    risk_tier: RiskTier
    ml_probability: float
    evaluation_basis: EvaluationBasis = "full"
    risk_reasons: list[str] = Field(default_factory=list)
    risk_delta: int | None = None


class StudentRiskProfile(BaseModel):
    risk_score: int
    risk_tier: RiskTier
    ml_probability: float
    evaluation_basis: EvaluationBasis = "full"
    risk_reasons: list[str] = Field(default_factory=list)
    grade_percent: float | None = None
    class_avg_percent: float | None = None
    completion_percent: float = 0.0
    overall_completion_percent: float | None = None
    has_completion_baseline: bool = True
    days_inactive: int = 0
    never_accessed: bool = False
    in_grace_period: bool = False
    trend_slope: float = 0.0
    due_activities: int = 0
    submitted_ungraded_count: int = 0


class RecommendedDoc(BaseModel):
    filename: str
    fileurl: str
    pagenumber: int
    topic: str = ""


class CourseInsightLLM(BaseModel):
    """Structured pedagogical summary generated by ChatGroq."""

    summary_html: str = Field(
        ...,
        description="Nhận xét tình hình học tập của lớp ngắn gọn, tiếng Việt tự nhiên, dễ hiểu dạng HTML (<p>, <h6>, <ul>, <li>, <strong>; KHÔNG dùng thẻ <img>; KHÔNG lặp lại mã JSON hay thuật ngữ kỹ thuật)",
    )


class StudentInsightLLM(BaseModel):
    """Structured student remediation summary generated by ChatGroq."""

    summary_html: str = Field(
        ...,
        description="Nhận xét chi tiết và 3-4 gợi ý hỗ trợ cá nhân hóa bằng tiếng Việt tự nhiên, dễ hiểu dạng HTML (<p>, <h6>, <ul>, <li>, <strong>; KHÔNG dùng thẻ <img>; KHÔNG lặp lại mã JSON hay thuật ngữ kỹ thuật)",
    )


class AnalyzeCourseResponse(BaseModel):
    response: str
    kpis: CourseKPIs
    bottlenecks: list[BottleneckActivity] = Field(default_factory=list)
    risk_students: list[RiskStudentOutput] = Field(default_factory=list)
    recommended_docs: list[RecommendedDoc] = Field(default_factory=list)
    trend_history: list[CourseSnapshotPoint] = Field(default_factory=list)
    evaluation_scope: EvaluationScope | None = None


class AnalyzeStudentResponse(BaseModel):
    response: str
    risk_profile: StudentRiskProfile
    recommended_docs: list[RecommendedDoc] = Field(default_factory=list)
    trend_history: list[StudentSnapshotPoint] = Field(default_factory=list)
    evaluation_scope: EvaluationScope | None = None
