<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use local_mychatbot\quiz_doc_settings;

class update_quiz_lowscore_threshold extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid'  => new external_value(PARAM_INT, 'Course ID'),
            'quizid'    => new external_value(PARAM_INT, 'Quiz ID (0 to update all quizzes in the course)', VALUE_DEFAULT, 0),
            'threshold' => new external_value(PARAM_FLOAT, 'Low-score percentage threshold (0..99)'),
        ]);
    }

    /**
     * Cập nhật ngưỡng phần trăm điểm thấp cho 1 quiz hoặc toàn bộ quiz của 1 khóa học,
     * đồng thời đối chiếu thêm/xóa các bản ghi gợi ý loại "lowscore" cho học viên.
     *
     * @param int $courseid
     * @param int $quizid
     * @param float $threshold
     * @return array
     */
    public static function execute($courseid, $quizid = 0, $threshold = 65.0) {
        global $DB, $USER;

        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid'  => $courseid,
            'quizid'    => $quizid,
            'threshold' => $threshold,
        ]);

        $courseid = (int)$params['courseid'];
        $quizid = (int)$params['quizid'];
        $threshold = (float)$params['threshold'];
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

        if (!quiz_doc_settings::table_ready() || !quiz_doc_settings::threshold_column_ready()) {
            throw new \moodle_exception(
                'Cột cấu hình ngưỡng điểm thấp chưa được khởi tạo. Vui lòng nâng cấp plugin trong Site administration → Notifications.'
            );
        }

        $normalized = quiz_doc_settings::normalize_threshold($threshold);

        if ($quizid > 0) {
            $quiz = $DB->get_record('quiz', ['id' => $quizid, 'course' => $courseid], 'id, name', IGNORE_MISSING);
            if (!$quiz) {
                throw new \moodle_exception('Quiz không tồn tại trong khóa học này.');
            }

            $res = quiz_doc_settings::set_quiz_threshold($quizid, $courseid, $normalized, $userid);
            $oldlabel = quiz_doc_settings::format_threshold($res['old_threshold']);
            $newlabel = quiz_doc_settings::format_threshold($res['new_threshold']);
            $added = (int)$res['added_count'];
            $removed = (int)$res['removed_count'];

            if (abs($res['new_threshold'] - $res['old_threshold']) < 0.0001) {
                $message = "Ngưỡng điểm thấp của \"{$quiz->name}\" vẫn đang là {$newlabel}%.";
            } else if ($res['new_threshold'] > $res['old_threshold']) {
                $detail = ($added > 0)
                    ? "thêm gợi ý ôn tập cho {$added} học viên"
                    : "chưa có thêm học viên nào rơi dưới ngưỡng mới";
                $message = "Đã tăng ngưỡng điểm thấp của \"{$quiz->name}\" từ {$oldlabel}% → {$newlabel}% ({$detail}).";
            } else {
                $detail = ($removed > 0)
                    ? "gỡ gợi ý điểm thấp cho {$removed} học viên"
                    : "không có bản ghi điểm thấp nào cần gỡ";
                $message = "Đã giảm ngưỡng điểm thấp của \"{$quiz->name}\" từ {$oldlabel}% → {$newlabel}% ({$detail}).";
            }

            return [
                'status'        => 'success',
                'updated_count' => 1,
                'old_threshold' => (float)$res['old_threshold'],
                'new_threshold' => (float)$res['new_threshold'],
                'added_count'   => $added,
                'removed_count' => $removed,
                'message'       => $message,
            ];
        }

        $res = quiz_doc_settings::set_course_thresholds($courseid, $normalized, $userid);
        $updated = (int)$res['updated_count'];
        $added = (int)$res['added_count'];
        $removed = (int)$res['removed_count'];
        $newlabel = quiz_doc_settings::format_threshold($res['new_threshold']);

        $parts = [];
        if ($added > 0) {
            $parts[] = "thêm {$added} gợi ý";
        }
        if ($removed > 0) {
            $parts[] = "gỡ {$removed} gợi ý";
        }
        $suffix = !empty($parts) ? ' (' . implode(', ', $parts) . ')' : '';

        return [
            'status'        => 'success',
            'updated_count' => $updated,
            'old_threshold' => -1.0,
            'new_threshold' => (float)$res['new_threshold'],
            'added_count'   => $added,
            'removed_count' => $removed,
            'message'       => "Đã áp dụng ngưỡng điểm thấp {$newlabel}% cho {$updated} bài Quiz trong khóa học{$suffix}.",
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'status'        => new external_value(PARAM_RAW, 'Operation status'),
            'updated_count' => new external_value(PARAM_INT, 'Number of updated quizzes'),
            'old_threshold' => new external_value(PARAM_FLOAT, 'Previous threshold for single quiz (-1 for course bulk)'),
            'new_threshold' => new external_value(PARAM_FLOAT, 'New saved threshold'),
            'added_count'   => new external_value(PARAM_INT, 'Number of student lowscore suggestions newly added'),
            'removed_count' => new external_value(PARAM_INT, 'Number of student lowscore suggestions removed'),
            'message'       => new external_value(PARAM_RAW, 'Human-readable status message'),
        ]);
    }
}
