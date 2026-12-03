<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class get_assignment_reminder_history extends external_api {
    /**
     * Xóa các bản ghi nhắc nhở bài tập cũ của user khi không còn bài tập nào cần nhắc.
     *
     * @param int $userid
     * @return void
     */
    private static function clear_stale_assignment_reminders(int $userid): void {
        global $DB;

        $DB->delete_records('local_mychatbot_assignment_reminders', ['userid' => $userid]);
        $DB->delete_records('local_mychatbot_assignment_reminder_allow', ['userid' => $userid]);
        $DB->delete_records('local_mychatbot_assignment_reminder_not_allow', ['userid' => $userid]);
    }

    public static function execute_parameters() {
        return new external_function_parameters([]);
    }

    public static function execute() {
        global $USER, $DB;

        self::validate_parameters(self::execute_parameters(), []);
        self::validate_context(\context_system::instance());

        $userid = (int)$USER->id;
        $cooldown = 60; // 1 minute
        // Kiểm tra cooldown
        $last = $DB->get_record(
            'local_mychatbot_assignment_reminders',
            ['userid' => $userid],
            'timecreated',
            IGNORE_MISSING
        );

        $timeelapsed = $last ? (time() - (int)$last->timecreated) : $cooldown + 1;
        if ($timeelapsed > $cooldown) {
            // Cooldown đã qua, gọi API
            $base_url = trim((string)get_config('local_mychatbot', 'fastapi_url'));
            if ($base_url === '') {
                throw new \moodle_exception('FastAPI URL is not configured.');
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
                self::clear_stale_assignment_reminders($userid);
                return [
                    'response'                           => "Bạn không tham gia học tập trong khóa học nào.",
                    'allowed_submission_assignments'     => [],
                    'not_allowed_submission_assignments' => [],
                    'timecreated'                        => time(),
                ];
            }

            $sql_1 = "SELECT
                        a.id AS assignment_id,
                        a.name AS assignment_name,
                        a.duedate AS assignment_duedate,
                        a.allowsubmissionsfromdate AS assignment_allowsubmissionsfromdate,
                        cm.id AS course_module_id
                    FROM {assign} AS a
                    JOIN {course_modules} AS cm ON a.id = cm.instance AND cm.course = a.course
                    JOIN {modules} AS m ON cm.module = m.id
                    WHERE a.course = ?
                    AND m.name = 'assign'
                    AND cm.visible = 1
                    AND cm.deletioninprogress = 0
                    AND a.duedate > UNIX_TIMESTAMP()
                    AND (
                        (NOT EXISTS (SELECT 1 FROM {assign_submission} AS asub WHERE asub.assignment = a.id AND asub.userid = ? AND asub.latest = 1)) OR
                        (EXISTS (SELECT 1 FROM {assign_submission} AS asub WHERE asub.assignment = a.id AND asub.userid = ? AND asub.latest = 1 AND asub.status != 'submitted'))
                    )";

            $reminder_data = [];
            foreach ($student_courses as $course) {
                $assignments = $DB->get_records_sql($sql_1, [$course['course_id'], $userid, $userid]);
                if (!empty($assignments)) {
                    $assignments_payload = [];
                    foreach ($assignments as $a) {
                        $assignments_payload[] = [
                            'assignment_id'                       => (int)$a->assignment_id,
                            'assignment_name'                     => (string)$a->assignment_name,
                            'assignment_duedate'                  => (int)$a->assignment_duedate,
                            'assignment_allowsubmissionsfromdate' => (int)$a->assignment_allowsubmissionsfromdate,
                            'course_module_id'                    => (int)$a->course_module_id,
                        ];
                    }
                    $reminder_data[] = [
                        'course_name'         => $course['course_name'],
                        'assignments_pending' => $assignments_payload,
                    ];
                }
            }

            if (empty($reminder_data)) {
                self::clear_stale_assignment_reminders($userid);
                return [
                    'response'                           => "Bạn không có assignment nào cần nhắc nhở.",
                    'allowed_submission_assignments'     => [],
                    'not_allowed_submission_assignments' => [],
                    'timecreated'                        => time(),
                ];
            }

            $postdata = [
                'user_id'       => $userid,
                'time_now'      => time(),
                'reminder_data' => $reminder_data,
            ];

            $payload_json = json_encode($postdata, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
            if ($payload_json === false) {
                throw new \moodle_exception('JSON encode error: ' . json_last_error_msg());
            }

            $reminder_endpoint = rtrim($base_url, '/') . '/reminder/assignment';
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
            \curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 10);
            \curl_setopt($ch, CURLOPT_TIMEOUT, 25);

            $raw_response = \curl_exec($ch);
            $httpcode = (int)\curl_getinfo($ch, CURLINFO_HTTP_CODE);
            $curl_error = \curl_error($ch);
            \curl_close($ch);

            if ($curl_error || $raw_response === false) {
                throw new \moodle_exception('cURL Error: ' . $curl_error);
            }
            if ($httpcode < 200 || $httpcode >= 400) {
                throw new \moodle_exception('API Error: ' . $httpcode . ' - ' . $raw_response);
            }

            $response_object = json_decode($raw_response);
            if (!is_object($response_object) || !isset($response_object->response)) {
                throw new \moodle_exception('Invalid JSON response from FastAPI /reminder/assignment.');
            }

            $now = time();
            $DB->delete_records('local_mychatbot_assignment_reminders', ['userid' => $userid]);
            $newreminder = new \stdClass();
            $newreminder->userid = $userid;
            $newreminder->content = (string)$response_object->response;
            $newreminder->timecreated = $now;
            $DB->insert_record('local_mychatbot_assignment_reminders', $newreminder);

            $allowed_resp = (isset($response_object->allowed_submission_assignments) && is_array($response_object->allowed_submission_assignments))
                ? $response_object->allowed_submission_assignments
                : [];
            $DB->delete_records('local_mychatbot_assignment_reminder_allow', ['userid' => $userid]);
            $return_allowed = [];
            foreach ($allowed_resp as $assignment) {
                if (!is_object($assignment)) {
                    continue;
                }
                $item = [
                    'content'          => (string)($assignment->content ?? ''),
                    'course_module_id' => (int)($assignment->course_module_id ?? 0),
                    'severity_level'   => (int)($assignment->severity_level ?? -1),
                ];
                $new_record = new \stdClass();
                $new_record->userid = $userid;
                $new_record->content = $item['content'];
                $new_record->course_module_id = $item['course_module_id'];
                $new_record->severity_level = $item['severity_level'];
                $DB->insert_record('local_mychatbot_assignment_reminder_allow', $new_record);
                $return_allowed[] = $item;
            }

            $not_allowed_resp = (isset($response_object->not_allowed_submission_assignments) && is_array($response_object->not_allowed_submission_assignments))
                ? $response_object->not_allowed_submission_assignments
                : [];
            $DB->delete_records('local_mychatbot_assignment_reminder_not_allow', ['userid' => $userid]);
            $return_not_allowed = [];
            foreach ($not_allowed_resp as $assignment) {
                if (!is_object($assignment)) {
                    continue;
                }
                $item = [
                    'content'          => (string)($assignment->content ?? ''),
                    'course_module_id' => (int)($assignment->course_module_id ?? 0),
                    'severity_level'   => (int)($assignment->severity_level ?? -1),
                ];
                $new_record = new \stdClass();
                $new_record->userid = $userid;
                $new_record->content = $item['content'];
                $new_record->course_module_id = $item['course_module_id'];
                $new_record->severity_level = $item['severity_level'];
                $DB->insert_record('local_mychatbot_assignment_reminder_not_allow', $new_record);
                $return_not_allowed[] = $item;
            }

            return [
                'response'                           => (string)$response_object->response,
                'allowed_submission_assignments'     => $return_allowed,
                'not_allowed_submission_assignments' => $return_not_allowed,
                'timecreated'                        => $now,
            ];
        }

        $reminder = $DB->get_record(
            'local_mychatbot_assignment_reminders',
            ['userid' => $userid]
        );
        if (empty($reminder)) {
            return [
                'response'                           => "Bạn không có assignment nào cần nhắc nhở.",
                'allowed_submission_assignments'     => [],
                'not_allowed_submission_assignments' => [],
                'timecreated'                        => time(),
            ];
        }

        $allowed_submission_assignments = $DB->get_records(
            'local_mychatbot_assignment_reminder_allow',
            ['userid' => $userid],
            'id ASC',
            'id, content, course_module_id, severity_level'
        );
        $not_allowed_submission_assignments = $DB->get_records(
            'local_mychatbot_assignment_reminder_not_allow',
            ['userid' => $userid],
            'id ASC',
            'id, content, course_module_id, severity_level'
        );

        $return_allowed = [];
        foreach ($allowed_submission_assignments as $item) {
            $return_allowed[] = [
                'content'          => (string)$item->content,
                'course_module_id' => (int)$item->course_module_id,
                'severity_level'   => (int)$item->severity_level,
            ];
        }

        $return_not_allowed = [];
        foreach ($not_allowed_submission_assignments as $item) {
            $return_not_allowed[] = [
                'content'          => (string)$item->content,
                'course_module_id' => (int)$item->course_module_id,
                'severity_level'   => (int)$item->severity_level,
            ];
        }

        return [
            'response'                           => (string)$reminder->content,
            'allowed_submission_assignments'     => $return_allowed,
            'not_allowed_submission_assignments' => $return_not_allowed,
            'timecreated'                        => (int)$reminder->timecreated,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'response'                           => new external_value(PARAM_RAW, 'Reminder response text'),
            'allowed_submission_assignments'     => new external_multiple_structure(
                new external_single_structure([
                    'content'          => new external_value(PARAM_RAW, 'Formatted assignment list'),
                    'course_module_id' => new external_value(PARAM_INT, 'module id of the assignment'),
                    'severity_level'   => new external_value(PARAM_INT, 'Severity level for the assignment reminder'),
                ])
            ),
            'not_allowed_submission_assignments' => new external_multiple_structure(
                new external_single_structure([
                    'content'          => new external_value(PARAM_RAW, 'Formatted assignment list'),
                    'course_module_id' => new external_value(PARAM_INT, 'module id of the assignment'),
                    'severity_level'   => new external_value(PARAM_INT, 'Severity level for the assignment reminder'),
                ])
            ),
            'timecreated'                        => new external_value(PARAM_INT, 'Timestamp of when the reminder was created in seconds'),
        ]);
    }
}
