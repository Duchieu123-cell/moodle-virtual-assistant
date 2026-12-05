<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;
use local_mychatbot\quiz_doc_settings;

class get_teacher_quiz_doc_settings extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([]);
    }

    /**
     * Lấy danh sách khóa học giảng viên phụ trách kèm toàn bộ Quiz và trạng thái cho phép gợi ý tài liệu loại "new".
     *
     * @return array
     */
    public static function execute() {
        global $DB, $USER;

        self::validate_parameters(self::execute_parameters(), []);
        self::validate_context(\context_system::instance());

        $userid = (int)$USER->id;
        $enrolled_courses = enrol_get_users_courses($userid, true, 'id, fullname, shortname');
        $courses_result = [];
        $table_ready = quiz_doc_settings::table_ready();
        $threshold_ready = quiz_doc_settings::threshold_column_ready();
        $default_allow = (quiz_doc_settings::DEFAULT_ALLOW_NEW === 1);
        $default_threshold = quiz_doc_settings::DEFAULT_LOWSCORE_THRESHOLD;

        $threshold_select = $threshold_ready
            ? ",\n                                s.lowscore_threshold AS lowscore_threshold"
            : '';

        $sql_with_settings = "SELECT
                                q.id AS quizid,
                                cm.id AS cmid,
                                q.name AS quizname,
                                q.timeopen AS timeopen,
                                q.timeclose AS timeclose,
                                cm.visible AS visible,
                                s.allow_new_doc_suggest AS allow_new_doc_suggest{$threshold_select}
                            FROM {quiz} AS q
                            JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                            JOIN {modules} AS m ON cm.module = m.id
                            LEFT JOIN {local_mychatbot_quiz_doc_settings} AS s ON s.quizid = q.id
                            WHERE q.course = :courseid
                            AND m.name = 'quiz'
                            AND cm.deletioninprogress = 0
                            ORDER BY cm.id ASC";

        $sql_without_settings = "SELECT
                                q.id AS quizid,
                                cm.id AS cmid,
                                q.name AS quizname,
                                q.timeopen AS timeopen,
                                q.timeclose AS timeclose,
                                cm.visible AS visible
                            FROM {quiz} AS q
                            JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                            JOIN {modules} AS m ON cm.module = m.id
                            WHERE q.course = :courseid
                            AND m.name = 'quiz'
                            AND cm.deletioninprogress = 0
                            ORDER BY cm.id ASC";

        foreach ($enrolled_courses as $course) {
            $courseid = (int)$course->id;
            $context = \context_course::instance($courseid);
            if (
                !has_capability('moodle/grade:viewall', $context, $userid) &&
                !has_capability('moodle/course:update', $context, $userid)
            ) {
                continue;
            }

            $rows = $DB->get_records_sql(
                $table_ready ? $sql_with_settings : $sql_without_settings,
                ['courseid' => $courseid]
            );

            $quizzes = [];
            foreach ($rows as $row) {
                $allowed = $default_allow;
                if ($table_ready && isset($row->allow_new_doc_suggest) && $row->allow_new_doc_suggest !== null) {
                    $allowed = ((int)$row->allow_new_doc_suggest === 1);
                }
                $threshold = $default_threshold;
                if ($threshold_ready && isset($row->lowscore_threshold) && $row->lowscore_threshold !== null) {
                    $threshold = round((float)$row->lowscore_threshold, 2);
                }
                $quizzes[] = [
                    'quizid'                => (int)$row->quizid,
                    'cmid'                  => (int)$row->cmid,
                    'quizname'              => (string)$row->quizname,
                    'timeopen'              => (int)$row->timeopen,
                    'timeclose'             => (int)$row->timeclose,
                    'visible'               => ((int)$row->visible === 1),
                    'allow_new_doc_suggest' => $allowed,
                    'lowscore_threshold'    => $threshold,
                ];
            }

            $courses_result[] = [
                'courseid'   => $courseid,
                'coursename' => (string)$course->fullname,
                'quizzes'    => $quizzes,
            ];
        }

        return [
            'default_allow_new'          => $default_allow,
            'default_lowscore_threshold' => $default_threshold,
            'min_lowscore_threshold'     => quiz_doc_settings::MIN_LOWSCORE_THRESHOLD,
            'max_lowscore_threshold'     => quiz_doc_settings::MAX_LOWSCORE_THRESHOLD,
            'courses'                    => $courses_result,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'default_allow_new'          => new external_value(PARAM_BOOL, 'Default policy for unconfigured quizzes'),
            'default_lowscore_threshold' => new external_value(PARAM_FLOAT, 'Default low-score percentage threshold'),
            'min_lowscore_threshold'     => new external_value(PARAM_FLOAT, 'Minimum allowed low-score percentage threshold'),
            'max_lowscore_threshold'     => new external_value(PARAM_FLOAT, 'Maximum allowed low-score percentage threshold'),
            'courses'                    => new external_multiple_structure(
                new external_single_structure([
                    'courseid'   => new external_value(PARAM_INT, 'Course ID'),
                    'coursename' => new external_value(PARAM_RAW, 'Course full name'),
                    'quizzes'    => new external_multiple_structure(
                        new external_single_structure([
                            'quizid'                => new external_value(PARAM_INT, 'Quiz ID'),
                            'cmid'                  => new external_value(PARAM_INT, 'Course module ID'),
                            'quizname'              => new external_value(PARAM_RAW, 'Quiz name'),
                            'timeopen'              => new external_value(PARAM_INT, 'Quiz open timestamp'),
                            'timeclose'             => new external_value(PARAM_INT, 'Quiz close timestamp'),
                            'visible'               => new external_value(PARAM_BOOL, 'Whether quiz is visible to students'),
                            'allow_new_doc_suggest' => new external_value(PARAM_BOOL, 'Whether type=new doc suggestions are enabled'),
                            'lowscore_threshold'    => new external_value(PARAM_FLOAT, 'Low-score percentage threshold for type=lowscore suggestions'),
                        ])
                    ),
                ])
            ),
        ]);
    }
}
