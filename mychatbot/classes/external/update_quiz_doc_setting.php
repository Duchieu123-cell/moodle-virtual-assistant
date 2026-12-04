<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use local_mychatbot\quiz_doc_settings;

class update_quiz_doc_setting extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Course ID'),
            'quizid'   => new external_value(PARAM_INT, 'Quiz ID (0 to update all quizzes in the course)', VALUE_DEFAULT, 0),
            'allow'    => new external_value(PARAM_BOOL, 'Allow type=new study document suggestions'),
        ]);
    }

    /**
     * Bật hoặc tắt gợi ý tài liệu loại "new" cho 1 quiz hoặc toàn bộ quiz của 1 khóa học.
     *
     * @param int $courseid
     * @param int $quizid
     * @param bool $allow
     * @return array
     */
    public static function execute($courseid, $quizid = 0, $allow = false) {
        global $DB, $USER;

        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid' => $courseid,
            'quizid'   => $quizid,
            'allow'    => $allow,
        ]);

        $courseid = (int)$params['courseid'];
        $quizid = (int)$params['quizid'];
        $allow = (bool)$params['allow'];
        $userid = (int)$USER->id;

        if ($courseid <= 1) {
            throw new \moodle_exception('Invalid course ID.');
        }

        $context = \context_course::instance($courseid);
        self::validate_context($context);

        if (
            !has_capability('moodle/course:update', $context, $userid) &&
            !has_capability('moodle/grade:viewall', $context, $userid)
        ) {
            throw new \required_capability_exception($context, 'moodle/course:update', 'nopermissions', '');
        }

        if (!quiz_doc_settings::table_ready()) {
            throw new \moodle_exception('Bảng cài đặt chưa được khởi tạo. Vui lòng nâng cấp plugin trong Site administration → Notifications.');
        }

        if ($quizid > 0) {
            $quiz = $DB->get_record('quiz', ['id' => $quizid, 'course' => $courseid], 'id, name', IGNORE_MISSING);
            if (!$quiz) {
                throw new \moodle_exception('Quiz không tồn tại trong khóa học này.');
            }
            quiz_doc_settings::set_quiz_setting($quizid, $courseid, $allow, $userid);
            $status_label = $allow ? 'Đã bật' : 'Đã tắt';
            return [
                'status'                => 'success',
                'updated_count'         => 1,
                'allow_new_doc_suggest' => $allow,
                'message'               => "{$status_label} gợi ý tài liệu (loại mới) cho \"{$quiz->name}\".",
            ];
        }

        $updated_count = quiz_doc_settings::set_course_settings($courseid, $allow, $userid);
        $status_label = $allow ? 'Đã bật' : 'Đã tắt';
        return [
            'status'                => 'success',
            'updated_count'         => $updated_count,
            'allow_new_doc_suggest' => $allow,
            'message'               => "{$status_label} gợi ý tài liệu (loại mới) cho {$updated_count} bài Quiz trong khóa học.",
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'status'                => new external_value(PARAM_RAW, 'Operation status'),
            'updated_count'         => new external_value(PARAM_INT, 'Number of updated quizzes'),
            'allow_new_doc_suggest' => new external_value(PARAM_BOOL, 'New allow state'),
            'message'               => new external_value(PARAM_RAW, 'Human-readable status message'),
        ]);
    }
}
