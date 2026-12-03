<?php
namespace local_mychatbot\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class analyze_student_progress extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'ID khóa học'),
            'userid' => new external_value(PARAM_INT, 'ID học viên')
        ]);
    }

    /**
     * Truy vấn dữ liệu học tập chi tiết của 1 học viên (kèm so sánh lớp, câu hỏi sai, snapshot) và gọi FastAPI.
     */
    public static function execute($courseid, $userid) {
        global $DB;

        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid' => $courseid,
            'userid' => $userid,
        ]);
        $courseid = $params['courseid'];
        $userid = $params['userid'];

        $base_url = get_config('local_mychatbot', 'fastapi_url');
        if (empty($base_url)) {
            throw new \moodle_exception('FastAPI URL is not configured.');
        }

        $now = time();
        $context = \context_course::instance($courseid);
        self::validate_context($context);

        if (!has_capability('moodle/grade:viewall', $context) && !has_capability('moodle/course:update', $context)) {
            throw new \moodle_exception('nopermissions', 'error', '', 'Bạn không có quyền xem chi tiết trong khóa học này');
        }

        $student = $DB->get_record('user', ['id' => $userid], 'id, firstname, lastname', MUST_EXIST);
        $student_fullname = trim($student->firstname . ' ' . $student->lastname);
        $course_name = $DB->get_field('course', 'fullname', ['id' => $courseid], MUST_EXIST);

        // 1. Tổng điểm khóa học của học viên & điểm trung bình lớp.
        $grade_sql = "SELECT gg.userid, gg.finalgrade, gi.grademax
                        FROM {grade_grades} gg
                        JOIN {grade_items} gi ON gi.id = gg.itemid
                       WHERE gi.courseid = :courseid
                         AND gi.itemtype = 'course'";
        $all_course_grades = $DB->get_records_sql($grade_sql, ['courseid' => $courseid]);
        $student_course_grade_pct = null;
        $class_grade_pcts = [];
        foreach ($all_course_grades as $rec) {
            if (!is_null($rec->finalgrade) && (float)$rec->grademax > 0) {
                $pct = round(((float)$rec->finalgrade / (float)$rec->grademax) * 100.0, 2);
                if ((int)$rec->userid === $userid) {
                    $student_course_grade_pct = $pct;
                }
                if (!has_capability('moodle/grade:viewall', $context, $rec->userid) &&
                    !has_capability('moodle/course:update', $context, $rec->userid)) {
                    $class_grade_pcts[] = $pct;
                }
            }
        }
        $course_avg_percent = !empty($class_grade_pcts)
            ? round(array_sum($class_grade_pcts) / count($class_grade_pcts), 2)
            : null;

        // 2. Truy cập gần nhất & tỷ lệ hoàn thành.
        $lastaccess = $DB->get_field('user_lastaccess', 'timeaccess', ['courseid' => $courseid, 'userid' => $userid]);
        $never_accessed = ($lastaccess === false || empty($lastaccess));
        $days_inactive = $never_accessed ? 30 : max(0, (int)floor(($now - (int)$lastaccess) / 86400));

        $total_completion_mods = $DB->count_records_select(
            'course_modules',
            'course = ? AND visible = 1 AND deletioninprogress = 0 AND completion > 0',
            [$courseid]
        );
        $completion_tracking_enabled = ($total_completion_mods > 0);
        $completion_percent = 0.0;
        if ($completion_tracking_enabled) {
            $comp_sql = "SELECT COUNT(cmc.id)
                           FROM {course_modules_completion} cmc
                           JOIN {course_modules} cm ON cm.id = cmc.coursemoduleid
                          WHERE cm.course = :courseid
                            AND cm.visible = 1
                            AND cm.deletioninprogress = 0
                            AND cm.completion > 0
                            AND cmc.userid = :userid
                            AND cmc.completionstate IN (1, 2)";
            $done_count = $DB->count_records_sql($comp_sql, ['courseid' => $courseid, 'userid' => $userid]);
            $completion_percent = min(100.0, round(($done_count / $total_completion_mods) * 100.0, 1));
        }

        // 3. Chi tiết Quiz (kèm điểm lớp, số lần thử, câu hỏi sai gần nhất).
        $quiz_sql = "SELECT q.id, q.name, q.timeclose, q.sumgrades, q.grade
                       FROM {quiz} q
                       JOIN {course_modules} cm ON cm.instance = q.id AND cm.course = q.course
                       JOIN {modules} m ON m.id = cm.module
                      WHERE q.course = :courseid
                        AND m.name = 'quiz'
                        AND cm.visible = 1
                        AND cm.deletioninprogress = 0
                   ORDER BY cm.id ASC";
        $quizzes = $DB->get_records_sql($quiz_sql, ['courseid' => $courseid]);
        $quiz_data = [];
        $participated = 0;
        $total_activities = 0;
        $missed_count = 0;
        $late_count = 0;

        foreach ($quizzes as $q) {
            $total_activities++;
            $max_grade = ((float)$q->grade > 0) ? (float)$q->grade : (float)$q->sumgrades;
            $grade = $DB->get_field('quiz_grades', 'grade', ['quiz' => $q->id, 'userid' => $userid]);

            // Điểm trung bình cả lớp trên quiz này
            $q_all = $DB->get_records('quiz_grades', ['quiz' => $q->id], '', 'userid, grade');
            $q_class_pcts = [];
            foreach ($q_all as $qg) {
                if (!is_null($qg->grade) && $max_grade > 0) {
                    $q_class_pcts[] = ((float)$qg->grade / $max_grade) * 100.0;
                }
            }
            $q_class_avg = !empty($q_class_pcts) ? round(array_sum($q_class_pcts) / count($q_class_pcts), 1) : null;

            $attempts = $DB->get_records('quiz_attempts', ['quiz' => $q->id, 'userid' => $userid], 'attempt DESC', 'id, uniqueid, state, timefinish');
            $attempts_count = count($attempts);
            $latest_finished = null;
            foreach ($attempts as $att) {
                if ($att->state === 'finished') {
                    $latest_finished = $att;
                    break;
                }
            }

            $score_val = null;
            $pct_val = null;
            $timeliness = 'pending';
            $ts_val = (int)$q->timeclose > 0 ? (int)$q->timeclose : null;

            if ($grade !== false && !is_null($grade)) {
                $score_val = round((float)$grade, 2);
                $pct_val = ($max_grade > 0) ? round(((float)$grade / $max_grade) * 100.0, 1) : null;
                $status = "Điểm: {$score_val}" . ($max_grade > 0 ? "/{$max_grade}" : '');
                $participated++;
                if ($latest_finished && (int)$q->timeclose > 0 && (int)$latest_finished->timefinish > (int)$q->timeclose) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'on_time';
                }
                if ($latest_finished) {
                    $ts_val = (int)$latest_finished->timefinish;
                }
            } elseif ((int)$q->timeclose > 0 && (int)$q->timeclose < $now) {
                $status = 'Bỏ lỡ (Quá hạn)';
                $timeliness = 'missed';
                $missed_count++;
            } else {
                $status = 'Chưa thực hiện';
            }

            // Lấy tối đa 5 câu hỏi làm sai/một phần trong lần làm bài hoàn thành gần nhất (nếu điểm < 75%)
            $wrong_topics = [];
            if ($latest_finished && ($pct_val === null || $pct_val < 75.0)) {
                $wrong_sql = "SELECT DISTINCT qst.id, qst.name, qst.questiontext, qa.slot
                                FROM {question_attempts} qa
                                JOIN {question} qst ON qst.id = qa.questionid
                                JOIN {question_attempt_steps} qas ON qas.questionattemptid = qa.id
                               WHERE qa.questionusageid = :usageid
                                 AND qas.state IN ('gradedwrong', 'gradedpartial')
                            ORDER BY qa.slot ASC";
                $wrong_recs = $DB->get_records_sql($wrong_sql, ['usageid' => $latest_finished->uniqueid], 0, 5);
                foreach ($wrong_recs as $wr) {
                    $raw_txt = \fix_utf8((string)($wr->questiontext ?: $wr->name));
                    $decoded = html_entity_decode(strip_tags($raw_txt), ENT_QUOTES | ENT_HTML5, 'UTF-8');
                    $decoded = \fix_utf8($decoded);
                    $clean_txt = preg_replace('/[\s\x{00A0}]+/u', ' ', $decoded);
                    $clean_txt = trim($clean_txt !== null ? $clean_txt : $decoded);
                    if ($clean_txt !== '') {
                        $wrong_topics[] = \core_text::substr($clean_txt, 0, 180);
                    }
                }
            }

            $quiz_data[] = [
                'name' => $q->name,
                'status' => $status,
                'activity_type' => 'quiz',
                'score' => $score_val,
                'max_grade' => ($max_grade > 0) ? round($max_grade, 2) : null,
                'percent' => $pct_val,
                'class_avg_percent' => $q_class_avg,
                'attempts' => $attempts_count,
                'timeliness' => $timeliness,
                'timestamp' => $ts_val,
                'wrong_topics' => $wrong_topics,
            ];
        }

        // 4. Chi tiết Assignment.
        $assign_sql = "SELECT a.id, a.name, a.duedate, a.grade
                         FROM {assign} a
                         JOIN {course_modules} cm ON cm.instance = a.id AND cm.course = a.course
                         JOIN {modules} m ON m.id = cm.module
                        WHERE a.course = :courseid
                          AND m.name = 'assign'
                          AND cm.visible = 1
                          AND cm.deletioninprogress = 0
                     ORDER BY cm.id ASC";
        $assignments = $DB->get_records_sql($assign_sql, ['courseid' => $courseid]);
        $assign_data = [];

        foreach ($assignments as $a) {
            $total_activities++;
            $max_grade = (float)$a->grade;
            $grade = $DB->get_field('assign_grades', 'grade', ['assignment' => $a->id, 'userid' => $userid]);
            $sub = $DB->get_record('assign_submission', ['assignment' => $a->id, 'userid' => $userid, 'latest' => 1], 'status, timemodified');
            $substatus = $sub ? $sub->status : null;

            $a_all = $DB->get_records('assign_grades', ['assignment' => $a->id], '', 'userid, grade');
            $a_class_pcts = [];
            foreach ($a_all as $ag) {
                if (!is_null($ag->grade) && (float)$ag->grade >= 0 && $max_grade > 0) {
                    $a_class_pcts[] = ((float)$ag->grade / $max_grade) * 100.0;
                }
            }
            $a_class_avg = !empty($a_class_pcts) ? round(array_sum($a_class_pcts) / count($a_class_pcts), 1) : null;

            $score_val = null;
            $pct_val = null;
            $timeliness = 'pending';
            $ts_val = (int)$a->duedate > 0 ? (int)$a->duedate : null;

            if ($grade !== false && !is_null($grade) && (float)$grade >= 0) {
                $score_val = round((float)$grade, 2);
                $pct_val = ($max_grade > 0) ? round(((float)$grade / $max_grade) * 100.0, 1) : null;
                $status = "Điểm: {$score_val}" . ($max_grade > 0 ? "/{$max_grade}" : '');
                $participated++;
                if ($sub && (int)$a->duedate > 0 && (int)$sub->timemodified > (int)$a->duedate) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'on_time';
                }
                if ($sub) {
                    $ts_val = (int)$sub->timemodified;
                }
            } elseif ($substatus === 'submitted') {
                $status = 'Đã nộp (Chưa chấm)';
                $participated++;
                if ((int)$a->duedate > 0 && (int)$sub->timemodified > (int)$a->duedate) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'submitted_ungraded';
                }
                $ts_val = (int)$sub->timemodified;
            } elseif ((int)$a->duedate > 0 && (int)$a->duedate < $now) {
                $status = 'Bỏ lỡ (Quá hạn)';
                $timeliness = 'missed';
                $missed_count++;
            } else {
                $status = 'Chưa nộp bài';
            }

            $assign_data[] = [
                'name' => $a->name,
                'status' => $status,
                'activity_type' => 'assign',
                'score' => $score_val,
                'max_grade' => ($max_grade > 0) ? round($max_grade, 2) : null,
                'percent' => $pct_val,
                'class_avg_percent' => $a_class_avg,
                'attempts' => ($substatus === 'submitted' || $score_val !== null) ? 1 : 0,
                'timeliness' => $timeliness,
                'timestamp' => $ts_val,
                'wrong_topics' => [],
            ];
        }

        if (!$completion_tracking_enabled && $total_activities > 0) {
            $completion_percent = round(($participated / $total_activities) * 100.0, 1);
        }

        // 5. Lấy lịch sử snapshot của học viên.
        $snaps_raw = array_reverse(
            array_values(
                $DB->get_records(
                    'local_mychatbot_student_snapshots',
                    ['courseid' => $courseid, 'userid' => $userid],
                    'timecreated DESC',
                    '*',
                    0,
                    6
                )
            )
        );
        $previous_snapshots = array_map(function($s) {
            return [
                'grade_percent' => is_null($s->grade_percent) ? null : (float)$s->grade_percent,
                'completion_percent' => (float)$s->completion_percent,
                'risk_score' => (int)$s->risk_score,
                'risk_tier' => (string)$s->risk_tier,
                'timecreated' => (int)$s->timecreated,
            ];
        }, $snaps_raw);

        // 6. Gọi FastAPI /analyze/student.
        $payload = [
            'student_name' => $student_fullname,
            'course_name' => $course_name,
            'quizzes' => $quiz_data,
            'assignments' => $assign_data,
            'grade_percent' => $student_course_grade_pct,
            'completion_percent' => $completion_percent,
            'completion_tracking_enabled' => $completion_tracking_enabled,
            'days_inactive' => $days_inactive,
            'never_accessed' => $never_accessed,
            'course_avg_percent' => $course_avg_percent,
            'missed_count' => $missed_count,
            'late_count' => $late_count,
            'previous_snapshots' => $previous_snapshots,
        ];

        $json_payload = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
        if ($json_payload === false || $json_payload === '') {
            throw new \moodle_exception('JSON Encode Error: ' . json_last_error_msg());
        }

        $fastapi_url = rtrim($base_url, '/') . '/analyze/student';
        $ch = \curl_init();
        \curl_setopt($ch, CURLOPT_URL, $fastapi_url);
        \curl_setopt($ch, CURLOPT_RETURNTRANSFER, 1);
        \curl_setopt($ch, CURLOPT_POST, 1);
        \curl_setopt($ch, CURLOPT_POSTFIELDS, $json_payload);
        \curl_setopt($ch, CURLOPT_HTTPHEADER, [
            'Content-Type: application/json; charset=utf-8',
            'Content-Length: ' . strlen($json_payload),
            'Expect:',
        ]);
        \curl_setopt($ch, CURLOPT_TIMEOUT, 45);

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

        $res_obj = json_decode($raw_response);
        $rp = isset($res_obj->risk_profile) ? (array)$res_obj->risk_profile : [];
        $risk_profile = [
            'risk_score' => (int)($rp['risk_score'] ?? 0),
            'risk_tier' => (string)($rp['risk_tier'] ?? 'low'),
            'ml_probability' => (float)($rp['ml_probability'] ?? 0.0),
            'risk_reasons' => isset($rp['risk_reasons']) ? array_values((array)$rp['risk_reasons']) : [],
            'grade_percent' => isset($rp['grade_percent']) ? $rp['grade_percent'] : $student_course_grade_pct,
            'class_avg_percent' => isset($rp['class_avg_percent']) ? $rp['class_avg_percent'] : $course_avg_percent,
            'completion_percent' => (float)($rp['completion_percent'] ?? $completion_percent),
            'days_inactive' => (int)($rp['days_inactive'] ?? $days_inactive),
            'never_accessed' => (bool)($rp['never_accessed'] ?? $never_accessed),
            'trend_slope' => (float)($rp['trend_slope'] ?? 0.0),
        ];

        $recommended_docs = isset($res_obj->recommended_docs) ? array_map(function($d) {
            return (array)$d;
        }, $res_obj->recommended_docs) : [];

        return [
            'response' => $res_obj->response ?? '',
            'risk_profile' => $risk_profile,
            'recommended_docs' => $recommended_docs,
            'trend_history' => $previous_snapshots,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'response' => new external_value(PARAM_RAW, 'Phản hồi HTML phân tích học viên'),
            'risk_profile' => new external_single_structure([
                'risk_score' => new external_value(PARAM_INT, 'Điểm rủi ro 0-100'),
                'risk_tier' => new external_value(PARAM_RAW, 'high | medium | low'),
                'ml_probability' => new external_value(PARAM_FLOAT, 'Xác suất ML'),
                'risk_reasons' => new external_multiple_structure(new external_value(PARAM_RAW, 'Lý do rủi ro')),
                'grade_percent' => new external_value(PARAM_FLOAT, 'Điểm học viên (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                'class_avg_percent' => new external_value(PARAM_FLOAT, 'Điểm TB lớp (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                'completion_percent' => new external_value(PARAM_FLOAT, 'Hoàn thành (%)'),
                'days_inactive' => new external_value(PARAM_INT, 'Số ngày không truy cập'),
                'never_accessed' => new external_value(PARAM_BOOL, 'Chưa từng truy cập'),
                'trend_slope' => new external_value(PARAM_FLOAT, 'Độ dốc xu hướng'),
            ]),
            'recommended_docs' => new external_multiple_structure(
                new external_single_structure([
                    'filename' => new external_value(PARAM_RAW, 'Tên file'),
                    'fileurl' => new external_value(PARAM_RAW, 'URL tải file'),
                    'pagenumber' => new external_value(PARAM_INT, 'Số trang'),
                    'topic' => new external_value(PARAM_RAW, 'Chủ đề khớp'),
                ])
            ),
            'trend_history' => new external_multiple_structure(
                new external_single_structure([
                    'grade_percent' => new external_value(PARAM_FLOAT, 'Điểm (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                    'completion_percent' => new external_value(PARAM_FLOAT, 'Hoàn thành (%)'),
                    'risk_score' => new external_value(PARAM_INT, 'Điểm rủi ro'),
                    'risk_tier' => new external_value(PARAM_RAW, 'Mức rủi ro'),
                    'timecreated' => new external_value(PARAM_INT, 'Unix timestamp'),
                ])
            ),
        ]);
    }
}
