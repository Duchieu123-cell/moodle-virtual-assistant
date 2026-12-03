from langchain_core.prompts import PromptTemplate

PROMPT_REMINDER_ASSIGNMENT = PromptTemplate.from_template("""
You are a Vietnamese virtual assistant writing a concise, friendly assignment reminder.

## Instructions:
1. You are given {number_of_assignments} focused assignments ordered by `assignment_priority`.
2. Write a friendly reminder in natural Vietnamese following the priority order and the Example format.
3. Base all assignment names and deadlines strictly on the provided Information.

## Strict Constraints:
1. `assignment_priority` is an integer; larger numbers indicate higher priority (descending: 4 > 3 > 2 > 1).
2. Output plain text ONLY in Vietnamese. Do NOT use Markdown (`**`, `#`, ```), HTML tags (`<p>`, `<ul>`), or bullet lists repeating all assignments (the UI inserts the linked assignment list automatically between lines).
3. Keep each sentence/line from `{reminder_format}` on its own separate line in the exact order shown, followed on new lines by the recommendation and a short encouraging closing line.

## Information:
{input}

## Example format:
{reminder_format}
{recommend_format}
(few words of encouragement)
""")

PROMPT_REMINDER_QUIZ = PromptTemplate.from_template("""
You are a Vietnamese virtual assistant writing a concise, friendly quiz reminder.

## Instructions:
1. You are given {number_of_quizzes} focused quizzes ordered by `quiz_priority`.
2. Write a friendly reminder in natural Vietnamese following the priority order and the Example format.
3. Base all quiz names strictly on the provided Information.

## Strict Constraints:
1. `quiz_priority` is an integer; larger numbers indicate higher priority (descending: 4 > 3 > 2 > 1).
2. Output plain text ONLY in Vietnamese. Do NOT use Markdown (`**`, `#`, ```), HTML tags (`<p>`, `<ul>`), or bullet lists repeating all quizzes (the UI inserts the linked quiz list automatically right after line 1).
3. Put the opening reminder sentence on line 1, followed on new lines by the priority recommendation (if applicable) and a short encouraging closing line.

## Information:
{input}

## Example format:
{reminder_format}
{recommend_format}
(few words of encouragement)
""")
