<?php
namespace local_mychatbot\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class get_doc_needed_for_quiz extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([]);
    }

    public static function execute() {
        global $USER, $DB;
        $grade_eval_cache = [];
        if (
            $DB->record_exists('local_mychatbot_quiz_doc_suggestion_content', ['userid' => $USER->id, 'content' => '...'])
        ) {
            $doc_needed_contents_sql = "SELECT *
                FROM {local_mychatbot_quiz_doc_suggestion_content} AS dnc
                WHERE dnc.userid = ?
                AND dnc.content = '...'
                ORDER BY dnc.timecreated ASC";

            $quizzes = $DB->get_recordset_sql($doc_needed_contents_sql, [$USER->id]);

            $sql = "SELECT q.id AS question_id, q.questiontext AS question_content
                    FROM {quiz_slots} qs
                    JOIN {question_references} qr ON qs.id = qr.itemid
                    JOIN (
                        SELECT questionbankentryid, MAX(version) AS max_version
                        FROM {question_versions}
                        GROUP BY questionbankentryid
                    ) latest_ver ON qr.questionbankentryid = latest_ver.questionbankentryid
                    JOIN {question_versions} qv ON latest_ver.questionbankentryid = qv.questionbankentryid AND latest_ver.max_version = qv.version
                    JOIN {question} q ON qv.questionid = q.id
                    WHERE qs.quizid = ?
                    AND qr.component = 'mod_quiz'
                    AND qr.questionarea = 'slot'
                    AND q.qtype IN ('multichoice', 'truefalse')
                    ORDER BY qs.slot ASC";
            $sql_answers = "SELECT qa.answer AS correct_answer
                            FROM {question_answers} qa
                            WHERE qa.question = ? AND qa.fraction > 0";

            $quizzes_data = [];
            $pending_content_ids = [];
            foreach ($quizzes as $quiz) {
                $quizid = (int)$quiz->quizid;
                $grade_for_call_api = null;
                $sumgrade_for_call_api = null;

                // Kiểm tra cài đặt giảng viên đối với loại 'new' (loại 'lowscore' luôn được phép).
                if ($quiz->type === 'new' && !\local_mychatbot\quiz_doc_settings::is_new_suggestion_allowed($quizid)) {
                    \local_mychatbot\quiz_doc_settings::cleanup_new_suggestions_for_quiz($quizid);
                    continue;
                }

                // Kiểm tra lại điểm hiệu lực theo đúng grademethod đối với loại 'lowscore'.
                if ($quiz->type === 'lowscore') {
                    if (!isset($grade_eval_cache[$quizid])) {
                        $grade_eval_cache[$quizid] = \local_mychatbot\quiz_grade_helper::evaluate_user_quiz_grade($quizid, (int)$USER->id);
                    }
                    $eval = $grade_eval_cache[$quizid];
                    if (!$eval['has_grade']) {
                        if ($eval['attempt_count'] === 0) {
                            \local_mychatbot\quiz_grade_helper::cleanup_lowscore_suggestions((int)$USER->id, $quizid);
                        }
                        continue;
                    }
                    if (!$eval['is_lowscore']) {
                        \local_mychatbot\quiz_grade_helper::cleanup_lowscore_suggestions((int)$USER->id, $quizid);
                        continue;
                    }
                    $grade_for_call_api = $eval['display_grade'];
                    $sumgrade_for_call_api = $eval['display_max_grade'];
                }

                $questions = $DB->get_recordset_sql($sql, [$quizid]);
                if (!$questions->valid()) {
                    $questions->close();
                    continue;
                }

                $quizname = $DB->get_field('quiz', 'name', ['id' => $quizid]);
                $questions_data = [];
                foreach ($questions as $question) {
                    $answers = $DB->get_recordset_sql($sql_answers, [$question->question_id]);
                    if (!$answers->valid()) {
                        $answers->close();
                        continue;
                    }
                    $answers_data = [];
                    foreach ($answers as $ans) {
                        $answers_data[] = strip_tags($ans->correct_answer);
                    }
                    $questions_data[] = [
                        'question_content' => strip_tags($question->question_content),
                        'answers'          => $answers_data
                    ];
                    $answers->close();
                }

                $questions->close();

                $course_name = $DB->get_field('course', 'fullname', ['id' => $quiz->courseid]);
                $pending_content_ids[$quizid][] = (int)$quiz->id;

                if ($quiz->type === 'lowscore') {
                    $quizzes_data[] = [
                        'quiz_id'     => $quizid,
                        'quiz_name'   => $quizname,
                        'course_name' => $course_name,
                        'questions'   => $questions_data,
                        'type'        => 'lowscore',
                        'grade'       => $grade_for_call_api,
                        'sumgrade'    => $sumgrade_for_call_api
                    ];
                } else {
                    $quizzes_data[] = [
                        'quiz_id'     => $quizid,
                        'quiz_name'   => $quizname,
                        'course_name' => $course_name,
                        'questions'   => $questions_data,
                        'type'        => 'new'
                    ];
                }
            }
            $quizzes->close();

            if (!empty($quizzes_data)) {
            // xử lý call api lấy tài liệu cần cho quiz ở đây
            $base_url = get_config('local_mychatbot', 'fastapi_url');
            if (empty($base_url)) {
                throw new \moodle_exception('FastAPI URL is not configured.');
            }

            $postdata = [
                'quizzes_data' => $quizzes_data
            ];
            $reminder_endpoint = rtrim($base_url, '/') . "/docs_suggest";
            $ch = \curl_init();
            \curl_setopt($ch, CURLOPT_URL, $reminder_endpoint);
            \curl_setopt($ch, CURLOPT_RETURNTRANSFER, 1);
            \curl_setopt($ch, CURLOPT_POST, 1);
            \curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($postdata, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE));
            \curl_setopt($ch, CURLOPT_HTTPHEADER, ['Content-Type: application/json; charset=utf-8', 'Expect:']);
            \curl_setopt($ch, CURLOPT_TIMEOUT, 60); // Set timeout to 60 seconds
            
            $raw_response = \curl_exec($ch);
            $httpcode = \curl_getinfo($ch, CURLINFO_HTTP_CODE);
            $curl_error = \curl_error($ch);
            \curl_close($ch);

            if ($curl_error) {
                throw new \moodle_exception('cURL Error: ' . $curl_error);
            }
            if ($httpcode >= 400) {
                throw new \moodle_exception('API Error: ' . $httpcode . ' - ' . $raw_response);
            }

            $response_object = json_decode($raw_response);

            $docs_data = (is_object($response_object) && isset($response_object->docs_data) && is_array($response_object->docs_data))
                ? $response_object->docs_data
                : [];
            // Cập nhật dữ liệu trả về (tra cứu theo contentid đã gửi để tránh dml_multiple_records_exception khi cùng tồn tại 'new' và 'lowscore').
            foreach ($docs_data as $doc) {
                if (!is_object($doc) || !isset($doc->quiz_id)) {
                    continue;
                }
                $doc_quizid = (int)$doc->quiz_id;
                $old_record = null;
                if (!empty($pending_content_ids[$doc_quizid])) {
                    $target_contentid = array_shift($pending_content_ids[$doc_quizid]);
                    $old_record = $DB->get_record(
                        'local_mychatbot_quiz_doc_suggestion_content',
                        ['id' => $target_contentid],
                        '*',
                        IGNORE_MISSING
                    );
                }
                if (!$old_record) {
                    $old_record = $DB->get_record(
                        'local_mychatbot_quiz_doc_suggestion_content',
                        ['userid' => $USER->id, 'quizid' => $doc_quizid, 'content' => '...'],
                        '*',
                        IGNORE_MULTIPLE
                    );
                }
                if (!$old_record) {
                    continue;
                }
                $old_record->content = $doc->content;
                $DB->update_record('local_mychatbot_quiz_doc_suggestion_content', $old_record);
                // Thêm các fileinfo
                $fileinfos = (isset($doc->fileinfos) && is_array($doc->fileinfos)) ? array_values($doc->fileinfos) : [];
                foreach ($fileinfos as $fileinfo) {
                    $fileinfo_record = new \stdClass();
                    $fileinfo_record->contentid = $old_record->id;
                    $fileinfo_record->filename = $fileinfo->filename;
                    $fileinfo_record->fileurl = $fileinfo->fileurl;
                    $fileinfo_record->pagenumber = $fileinfo->pagenumber;
                    $DB->insert_record('local_mychatbot_quiz_doc_suggestion_references', $fileinfo_record);
                }
            }
            }
        }

        // Trả về bộ dữ liệu old và new
        $old = [];
        $new = [];
        $recs = $DB->get_records(
            'local_mychatbot_quiz_doc_suggestion_content',
            ['userid' => $USER->id],
            'timecreated ASC',
            '*'
        );
        foreach ($recs as $rec) {
            // Bảo vệ lớp cuối: lọc loại 'new' đã bị giảng viên tắt và xác thực lại điểm hiệu lực với loại 'lowscore'.
            if ($rec->type === 'new' && !\local_mychatbot\quiz_doc_settings::is_new_suggestion_allowed((int)$rec->quizid)) {
                \local_mychatbot\quiz_doc_settings::cleanup_new_suggestions_for_quiz((int)$rec->quizid);
                continue;
            }
            if ($rec->type === 'lowscore') {
                $rec_quizid = (int)$rec->quizid;
                if (!isset($grade_eval_cache[$rec_quizid])) {
                    $grade_eval_cache[$rec_quizid] = \local_mychatbot\quiz_grade_helper::evaluate_user_quiz_grade($rec_quizid, (int)$USER->id);
                }
                $eval = $grade_eval_cache[$rec_quizid];
                if (!$eval['has_grade']) {
                    if ($eval['attempt_count'] === 0) {
                        \local_mychatbot\quiz_grade_helper::cleanup_lowscore_suggestions((int)$USER->id, $rec_quizid);
                    }
                    continue;
                }
                if (!$eval['is_lowscore']) {
                    \local_mychatbot\quiz_grade_helper::cleanup_lowscore_suggestions((int)$USER->id, $rec_quizid);
                    continue;
                }
            }
            if ($rec->content === '...') {
                continue;
            }
            $fileinfos = $DB->get_records(
                'local_mychatbot_quiz_doc_suggestion_references',
                ['contentid' => $rec->id],
                'filename, fileurl, pagenumber'
            );
            $item = [
                'content'     => $rec->content,
                'timecreated' => $rec->timecreated,
                'fileinfos'   => array_values($fileinfos)
            ];
            if ($rec->latest == 1) {
                $new[] = $item;
                $rec->latest = 0;
                $DB->update_record('local_mychatbot_quiz_doc_suggestion_content', $rec);
            } else {
                $old[] = $item;
            }
        }
        return [
            'old' => $old,
            'new' => $new
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'old' => new external_multiple_structure(
                new external_single_structure([
                    'content'     => new external_value(PARAM_RAW, 'Formatted quiz list'),
                    'timecreated' => new external_value(PARAM_INT, 'Timestamp'),
                    'fileinfos'   => new external_multiple_structure(
                        new external_single_structure([
                            'filename'   => new external_value(PARAM_RAW, 'File name'),
                            'fileurl'    => new external_value(PARAM_RAW, 'File URL'),
                            'pagenumber' => new external_value(PARAM_INT, 'Page number')
                        ])
                    )
                ])
            ),
            'new' => new external_multiple_structure(
                new external_single_structure([
                    'content'     => new external_value(PARAM_RAW, 'Formatted quiz list'),
                    'timecreated' => new external_value(PARAM_INT, 'Timestamp'),
                    'fileinfos'   => new external_multiple_structure(
                        new external_single_structure([
                            'filename'   => new external_value(PARAM_RAW, 'File name'),
                            'fileurl'    => new external_value(PARAM_RAW, 'File URL'),
                            'pagenumber' => new external_value(PARAM_INT, 'Page number')
                        ])
                    )
                ])
            ),
        ]);
    }
}