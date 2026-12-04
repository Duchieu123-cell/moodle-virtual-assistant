from pydantic import BaseModel, Field


# Assignment request models
class AssignmentData(BaseModel):
    assignment_id: int
    assignment_name: str
    assignment_duedate: int
    assignment_allowsubmissionsfromdate: int
    course_module_id: int


class AssignmentReminderItem(BaseModel):
    course_name: str
    assignments_pending: list[AssignmentData] = Field(default_factory=list)


class AssignReminderRequestItem(BaseModel):
    user_id: int
    time_now: int
    reminder_data: list[AssignmentReminderItem] = Field(default_factory=list)


# Quiz request models
class ArmState(BaseModel):
    armid: int
    alpha: float = 1.0
    beta: float = 1.0


class QuizData(BaseModel):
    quiz_id: int
    quiz_name: str
    quiz_timeclose: int
    quiz_timelimit: int
    course_module_id: int
    allow_new_doc_suggest: bool = True


class QuizReminderItem(BaseModel):
    course_name: str
    total_quizzes_of_course: int
    missed_quizzes_count: int
    quizzes: list[QuizData] = Field(default_factory=list)


class QuizReminderRequestItem(BaseModel):
    user_id: int
    time_now: int
    arms_state: list[ArmState] = Field(default_factory=list)
    reminder_data: list[QuizReminderItem] = Field(default_factory=list)


# Shared & Response models (match Moodle PHP callers)
class FormattedReminderItem(BaseModel):
    content: str
    course_module_id: int
    severity_level: int


class AssignReminderResponse(BaseModel):
    response: str
    allowed_submission_assignments: list[FormattedReminderItem] = Field(default_factory=list)
    not_allowed_submission_assignments: list[FormattedReminderItem] = Field(default_factory=list)


class QuizTimeSuggestionItem(BaseModel):
    quiz_id: int
    quiz_name: str
    course_name: str
    course_module_id: int
    suggested_time: int


class RemindedQuizLogItem(BaseModel):
    quiz_id: int
    arm_id: int


class QuizReminderResponse(BaseModel):
    response: str
    formatted_quizzes: list[FormattedReminderItem] = Field(default_factory=list)
    suggestion_title: str = ""
    suggestion_list: list[QuizTimeSuggestionItem] = Field(default_factory=list)
    doc_needed_quizid: int = 0
    reminded_quizzes: list[RemindedQuizLogItem] = Field(default_factory=list)
