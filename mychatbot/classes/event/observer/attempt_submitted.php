<?php
namespace local_mychatbot\event\observer;

defined('MOODLE_INTERNAL') || die();

class attempt_submitted {
    /**
     * Đảm bảo user có đủ 5 bandit arms (armid 1..5) trong DB.
     *
     * @param int $userid
     * @return array
     */
    private static function ensure_bandit_arms(int $userid): array {
        global $DB;

        $arms = $DB->get_records(
            'local_mychatbot_quiz_reminder_bandit_arms',
            ['userid' => $userid],
            'armid ASC',
            'armid, alpha, beta'
        );

        if (empty($arms)) {
            for ($armid = 1; $armid <= 5; $armid++) {
                $record = new \stdClass();
                $record->userid = $userid;
                $record->armid = $armid;
                $record->alpha = 1;
                $record->beta = 1;
                $DB->insert_record('local_mychatbot_quiz_reminder_bandit_arms', $record);
            }
            $arms = $DB->get_records(
                'local_mychatbot_quiz_reminder_bandit_arms',
                ['userid' => $userid],
                'armid ASC',
                'armid, alpha, beta'
            );
        }

        return $arms;
    }

    /**
     * Xóa các bản ghi nhắc nhở quiz và gợi ý lịch học cũ của user khi không còn quiz nào cần nhắc.
     *
     * @param int $userid
     * @return void
     */
    private static function clear_stale_quiz_reminders(int $userid): void {
        global $DB;

        $DB->delete_records('local_mychatbot_quiz_reminders', ['userid' => $userid]);
        $DB->delete_records('local_mychatbot_quiz_reminder_formatted', ['userid' => $userid]);
        $DB->delete_records('local_mychatbot_quiz_time_suggestion_titles', ['userid' => $userid]);
        $DB->delete_records('local_mychatbot_quiz_time_suggestions', ['userid' => $userid]);
    }

    /**
     * Bắt sự kiện \mod_quiz\event\attempt_submitted.
     *
     * @param \mod_quiz\event\attempt_submitted $event Đối tượng sự kiện
     * @return void
     */
    public static function execute(\mod_quiz\event\attempt_submitted $event) {
        global $DB;

        $userid = !empty($event->relateduserid) ? (int)$event->relateduserid : (int)$event->userid;
        $quizid = isset($event->other['quizid']) ? (int)$event->other['quizid'] : 0;

        if ($quizid <= 0 || $userid <= 0) {
            return;
        }

        try {
            // Kiểm tra: trong tất cả lần làm bài quiz này, lần điểm cao nhất là bao nhiêu.
            $sql = "SELECT MAX(qa.sumgrades) AS maxgrade
                    FROM {quiz_attempts} AS qa
                    WHERE qa.quiz = ?
                    AND qa.userid = ?
                    AND qa.state = 'finished'";

            $maxgrade_record = $DB->get_record_sql($sql, [$quizid, $userid]);
            $totalgradeofquiz = (float)$DB->get_field('quiz', 'sumgrades', ['id' => $quizid]);

            if (
                !$DB->record_exists(
                    'local_mychatbot_quiz_doc_suggestion_content',
                    ['userid' => $userid, 'quizid' => $quizid, 'type' => 'lowscore']
                )
            ) {
                if ($maxgrade_record && $maxgrade_record->maxgrade !== null && $totalgradeofquiz > 0) {
                    $percentage = ((float)$maxgrade_record->maxgrade / $totalgradeofquiz) * 100;
                    if ($percentage <= 65) {
                        // Nếu điểm cao nhất <= 65% thì thêm docs_needed_content type lowscore.
                        $courseid = (int)$DB->get_field('quiz', 'course', ['id' => $quizid]);
                        if ($courseid > 0) {
                            $new_doc_needed = new \stdClass();
                            $new_doc_needed->userid = $userid;
                            $new_doc_needed->quizid = $quizid;
                            $new_doc_needed->courseid = $courseid;
                            $new_doc_needed->content = '...';
                            $new_doc_needed->timecreated = time();
                            $new_doc_needed->latest = 1;
                            $new_doc_needed->type = 'lowscore';
                            $DB->insert_record(
                                'local_mychatbot_quiz_doc_suggestion_content',
                                $new_doc_needed
                            );
                        }
                    }
                }
            } else {
                // Nếu đã có thì check lại điểm cao nhất, nếu > 65% thì xóa bản ghi.
                if ($maxgrade_record && $maxgrade_record->maxgrade !== null && $totalgradeofquiz > 0) {
                    $percentage = ((float)$maxgrade_record->maxgrade / $totalgradeofquiz) * 100;
                    if ($percentage > 65) {
                        $DB->delete_records(
                            'local_mychatbot_quiz_doc_suggestion_content',
                            ['userid' => $userid, 'quizid' => $quizid, 'type' => 'lowscore']
                        );
                    }
                }
            }

            if (
                $DB->record_exists(
                    'local_mychatbot_quiz_doc_suggestion_content',
                    ['userid' => $userid, 'quizid' => $quizid, 'content' => '...', 'type' => 'new']
                )
            ) {
                $DB->delete_records(
                    'local_mychatbot_quiz_doc_suggestion_content',
                    ['userid' => $userid, 'quizid' => $quizid, 'content' => '...', 'type' => 'new']
                );
            }

            $reminded_quiz_log = $DB->get_record(
                'local_mychatbot_quiz_reminder_logs',
                ['userid' => $userid, 'quizid' => $quizid],
                '*',
                IGNORE_MULTIPLE
            );
            if (!$reminded_quiz_log) {
                return;
            }

            self::ensure_bandit_arms($userid);

            $primary_armid = (int)$reminded_quiz_log->armid;
            $user_bandit_arm = $DB->get_record(
                'local_mychatbot_quiz_reminder_bandit_arms',
                ['userid' => $userid, 'armid' => $primary_armid]
            );

            if (!$user_bandit_arm) {
                return;
            }

            $arms_to_update = [];
            $user_bandit_arm->alpha = (int)$user_bandit_arm->alpha + 1;
            $arms_to_update[$primary_armid] = $user_bandit_arm;

            $DB->delete_records(
                'local_mychatbot_quiz_reminder_logs',
                ['userid' => $userid, 'quizid' => $quizid]
            );

            $remain_reminded_quizzes = $DB->get_records(
                'local_mychatbot_quiz_reminder_logs',
                ['userid' => $userid]
            );

            if (!empty($remain_reminded_quizzes)) {
                $now = time();
                foreach ($remain_reminded_quizzes as $quiz) {
                    $time_close_of_quiz = $DB->get_record(
                        'quiz',
                        ['id' => (int)$quiz->quizid],
                        'timeclose'
                    );

                    if (
                        $time_close_of_quiz &&
                        (int)$time_close_of_quiz->timeclose > 0 &&
                        (int)$time_close_of_quiz->timeclose < $now
                    ) {
                        // Quiz đã đóng mà học viên chưa làm, tăng beta thêm 1 cho đúng arm đã nhắc.
                        $armid = (int)$quiz->armid;
                        if (!isset($arms_to_update[$armid])) {
                            $arm = $DB->get_record(
                                'local_mychatbot_quiz_reminder_bandit_arms',
                                ['userid' => $userid, 'armid' => $armid]
                            );
                            if ($arm) {
                                $arms_to_update[$armid] = $arm;
                            }
                        }
                        if (isset($arms_to_update[$armid])) {
                            $arms_to_update[$armid]->beta = (int)$arms_to_update[$armid]->beta + 1;
                        }
                    }
                }

                $DB->delete_records(
                    'local_mychatbot_quiz_reminder_logs',
                    ['userid' => $userid]
                );
            }

            foreach ($arms_to_update as $arm_record) {
                $DB->update_record(
                    'local_mychatbot_quiz_reminder_bandit_arms',
                    $arm_record
                );
            }

            // Gọi API để lấy nhắc nhở mới (không throw exception làm gián đoạn quá trình nộp bài).
            $base_url = trim((string)get_config('local_mychatbot', 'fastapi_url'));
            if ($base_url === '') {
                debugging('local_mychatbot attempt_submitted: FastAPI URL is not configured.', DEBUG_DEVELOPER);
                return;
            }

            $user_arms_state = self::ensure_bandit_arms($userid);
            $arms_payload = [];
            foreach ($user_arms_state as $arm) {
                $arms_payload[] = [
                    'armid' => (int)$arm->armid,
                    'alpha' => (float)$arm->alpha,
                    'beta'  => (float)$arm->beta,
                ];
            }

            $enrolled_courses = enrol_get_users_courses($userid, true);
            $student_courses = [];
            foreach ($enrolled_courses as $course) {
                $context = \context_course::instance($course->id);
                if (
                    has_capability('moodle/grade:viewall', $context, $userid) ||
                    has_capability('moodle/course:update', $context, $userid)
                ) {
                    continue;
                }
                $student_courses[] = [
                    'course_id'   => (int)$course->id,
                    'course_name' => (string)$course->fullname,
                ];
            }

            if (empty($student_courses)) {
                self::clear_stale_quiz_reminders($userid);
                return;
            }

            $sql_1 = "SELECT
                        q.id AS quiz_id,
                        q.name AS quiz_name,
                        q.timeclose AS quiz_timeclose,
                        q.timelimit AS quiz_timelimit,
                        cm.id AS course_module_id
                    FROM {quiz} AS q
                    JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                    JOIN {modules} AS m ON cm.module = m.id
                    WHERE q.course = ?
                    AND m.name = 'quiz'
                    AND cm.visible = 1
                    AND cm.deletioninprogress = 0
                    AND q.timeopen < UNIX_TIMESTAMP()
                    AND q.timeclose > UNIX_TIMESTAMP()
                    AND (
                        (NOT EXISTS (SELECT 1 FROM {quiz_attempts} AS qa WHERE qa.quiz = q.id AND qa.userid = ?)) OR
                        (EXISTS (SELECT 1 FROM {quiz_attempts} AS qa WHERE qa.quiz = q.id AND qa.userid = ? AND qa.state != 'finished'))
                    )";

            $sql_2 = "SELECT COUNT(q.id)
                    FROM {quiz} AS q
                    JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                    JOIN {modules} AS m ON cm.module = m.id
                    WHERE q.course = ?
                    AND m.name = 'quiz'
                    AND cm.visible = 1
                    AND cm.deletioninprogress = 0";

            $sql_3 = "SELECT COUNT(q.id)
                    FROM {quiz} AS q
                    JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                    JOIN {modules} AS m ON cm.module = m.id
                    WHERE q.course = ?
                    AND m.name = 'quiz'
                    AND cm.visible = 1
                    AND cm.deletioninprogress = 0
                    AND q.timeclose > 0
                    AND q.timeclose < UNIX_TIMESTAMP()
                    AND NOT EXISTS (
                        SELECT 1
                        FROM {quiz_attempts} AS qa
                        WHERE qa.quiz = q.id
                        AND qa.userid = ?
                    )";

            $reminder_data = [];
            foreach ($student_courses as $course) {
                $quizzes = $DB->get_records_sql($sql_1, [$course['course_id'], $userid, $userid]);
                if (!empty($quizzes)) {
                    $total_quizzes_of_course = (int)$DB->count_records_sql($sql_2, [$course['course_id']]);
                    $missed_quizzes_count = (int)$DB->count_records_sql($sql_3, [$course['course_id'], $userid]);
                    $quiz_ids = array_map(static function($q) {
                        return (int)$q->quiz_id;
                    }, array_values($quizzes));
                    $allowed_map = \local_mychatbot\quiz_doc_settings::get_allowed_map_for_quizzes($quiz_ids);
                    $quizzes_payload = [];
                    foreach ($quizzes as $q) {
                        $qid = (int)$q->quiz_id;
                        $quizzes_payload[] = [
                            'quiz_id'               => $qid,
                            'quiz_name'             => (string)$q->quiz_name,
                            'quiz_timeclose'        => (int)$q->quiz_timeclose,
                            'quiz_timelimit'        => (int)$q->quiz_timelimit,
                            'course_module_id'      => (int)$q->course_module_id,
                            'allow_new_doc_suggest' => (bool)($allowed_map[$qid] ?? false),
                        ];
                    }
                    $reminder_data[] = [
                        'course_name'             => $course['course_name'],
                        'total_quizzes_of_course' => $total_quizzes_of_course,
                        'missed_quizzes_count'    => $missed_quizzes_count,
                        'quizzes'                 => $quizzes_payload,
                    ];
                }
            }

            if (empty($reminder_data)) {
                self::clear_stale_quiz_reminders($userid);
                return;
            }

            $postdata = [
                'user_id'       => $userid,
                'time_now'      => time(),
                'arms_state'    => $arms_payload,
                'reminder_data' => $reminder_data,
            ];

            $payload_json = json_encode($postdata, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
            if ($payload_json === false) {
                debugging(
                    'local_mychatbot attempt_submitted: JSON encode failed: ' . json_last_error_msg(),
                    DEBUG_DEVELOPER
                );
                return;
            }

            $reminder_endpoint = rtrim($base_url, '/') . '/reminder/quiz';
            $ch = \curl_init();
            \curl_setopt($ch, CURLOPT_URL, $reminder_endpoint);
            \curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
            \curl_setopt($ch, CURLOPT_POST, true);
            \curl_setopt($ch, CURLOPT_POSTFIELDS, $payload_json);
            \curl_setopt($ch, CURLOPT_HTTPHEADER, [
                'Content-Type: application/json; charset=utf-8',
                'Content-Length: ' . strlen($payload_json),
                'Expect:',
            ]);
            \curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 5);
            \curl_setopt($ch, CURLOPT_TIMEOUT, 15);

            $raw_response = \curl_exec($ch);
            $httpcode = (int)\curl_getinfo($ch, CURLINFO_HTTP_CODE);
            $curl_error = \curl_error($ch);
            \curl_close($ch);

            if ($curl_error || $raw_response === false) {
                debugging('local_mychatbot attempt_submitted cURL error: ' . $curl_error, DEBUG_DEVELOPER);
                return;
            }
            if ($httpcode < 200 || $httpcode >= 400) {
                debugging(
                    'local_mychatbot attempt_submitted API error: ' . $httpcode . ' - ' . $raw_response,
                    DEBUG_DEVELOPER
                );
                return;
            }

            $response_object = json_decode($raw_response);
            if (!is_object($response_object) || !isset($response_object->response)) {
                debugging('local_mychatbot attempt_submitted: Invalid JSON response from /reminder/quiz.', DEBUG_DEVELOPER);
                return;
            }

            $now = time();
            $doc_needed_quizid = isset($response_object->doc_needed_quizid) ? (int)$response_object->doc_needed_quizid : 0;

            if (
                $doc_needed_quizid > 0 &&
                \local_mychatbot\quiz_doc_settings::is_new_suggestion_allowed($doc_needed_quizid) &&
                !$DB->record_exists(
                    'local_mychatbot_quiz_doc_suggestion_content',
                    ['userid' => $userid, 'quizid' => $doc_needed_quizid]
                )
            ) {
                $courseid = (int)$DB->get_field('quiz', 'course', ['id' => $doc_needed_quizid]);
                if ($courseid > 0) {
                    $new_doc_needed = new \stdClass();
                    $new_doc_needed->userid = $userid;
                    $new_doc_needed->quizid = $doc_needed_quizid;
                    $new_doc_needed->courseid = $courseid;
                    $new_doc_needed->content = '...';
                    $new_doc_needed->timecreated = $now;
                    $new_doc_needed->latest = 1;
                    $new_doc_needed->type = 'new';
                    $DB->insert_record(
                        'local_mychatbot_quiz_doc_suggestion_content',
                        $new_doc_needed
                    );
                }
            }

            $reminded_quizzes = (isset($response_object->reminded_quizzes) && is_array($response_object->reminded_quizzes))
                ? $response_object->reminded_quizzes
                : [];
            foreach ($reminded_quizzes as $reminded_quiz) {
                if (!is_object($reminded_quiz)) {
                    continue;
                }
                $new_record = new \stdClass();
                $new_record->userid = $userid;
                $new_record->quizid = (int)($reminded_quiz->quiz_id ?? 0);
                $new_record->armid = (int)($reminded_quiz->arm_id ?? 1);
                $new_record->timecreated = $now;
                if ($new_record->quizid > 0) {
                    $DB->insert_record('local_mychatbot_quiz_reminder_logs', $new_record);
                }
            }

            $DB->delete_records('local_mychatbot_quiz_reminders', ['userid' => $userid]);
            $newreminder = new \stdClass();
            $newreminder->userid = $userid;
            $newreminder->content = (string)$response_object->response;
            $newreminder->timecreated = $now;
            $newreminder->latest = 1;
            $DB->insert_record('local_mychatbot_quiz_reminders', $newreminder);

            $formatted_quizzes = (isset($response_object->formatted_quizzes) && is_array($response_object->formatted_quizzes))
                ? $response_object->formatted_quizzes
                : [];
            $DB->delete_records('local_mychatbot_quiz_reminder_formatted', ['userid' => $userid]);
            foreach ($formatted_quizzes as $formatted_quiz) {
                if (!is_object($formatted_quiz)) {
                    continue;
                }
                $new_record = new \stdClass();
                $new_record->userid = $userid;
                $new_record->content = (string)($formatted_quiz->content ?? '');
                $new_record->course_module_id = (int)($formatted_quiz->course_module_id ?? 0);
                $new_record->severity_level = (int)($formatted_quiz->severity_level ?? -1);
                $DB->insert_record('local_mychatbot_quiz_reminder_formatted', $new_record);
            }

            $DB->delete_records('local_mychatbot_quiz_time_suggestion_titles', ['userid' => $userid]);
            $DB->delete_records('local_mychatbot_quiz_time_suggestions', ['userid' => $userid]);

            $suggestion_title = isset($response_object->suggestion_title) ? (string)$response_object->suggestion_title : '';
            $suggestion_list = (isset($response_object->suggestion_list) && is_array($response_object->suggestion_list))
                ? $response_object->suggestion_list
                : [];

            if ($suggestion_title !== '' && !empty($suggestion_list)) {
                $new_title = new \stdClass();
                $new_title->userid = $userid;
                $new_title->title = $suggestion_title;
                $new_title->timecreated = $now;
                $DB->insert_record('local_mychatbot_quiz_time_suggestion_titles', $new_title);

                foreach ($suggestion_list as $suggestion) {
                    if (!is_object($suggestion)) {
                        continue;
                    }
                    $rec = new \stdClass();
                    $rec->userid = $userid;
                    $rec->quizid = (int)($suggestion->quiz_id ?? 0);
                    $rec->quizname = \core_text::substr((string)($suggestion->quiz_name ?? ''), 0, 255);
                    $rec->coursename = \core_text::substr((string)($suggestion->course_name ?? ''), 0, 255);
                    $rec->cmid = (int)($suggestion->course_module_id ?? 0);
                    $rec->suggestedtime = (int)($suggestion->suggested_time ?? 0);
                    $rec->accepted = 0;
                    $DB->insert_record('local_mychatbot_quiz_time_suggestions', $rec);
                }
            }
        } catch (\Throwable $e) {
            debugging('local_mychatbot attempt_submitted observer error: ' . $e->getMessage(), DEBUG_DEVELOPER);
        }

        return;
    }
}
