<?php
namespace local_mychatbot\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;
use local_mychatbot\analytics_helper;

class analyze_student_progress extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'ID khóa học'),
            'userid' => new external_value(PARAM_INT, 'ID học viên')
        ]);
    }

    /**
     * Truy vấn dữ liệu học tập chi tiết có nhận thức thời gian của 1 học viên
     * (đồng nhất 100% logic với analyze_course_progress) và gọi FastAPI.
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
        $course_record = $DB->get_record('course', ['id' => $courseid], 'id, fullname, startdate, enddate', MUST_EXIST);
        $course_name = $course_record->fullname;
        $course_startdate = (int)$course_record->startdate;
        $course_enddate = (int)$course_record->enddate;

        // 1. Lấy tập học viên active (loại trừ GV/quản lý) để tính chuẩn lớp & điểm TB lớp nhất quán.
        $students_map = analytics_helper::get_active_students($context);
        if (!isset($students_map[$userid])) {
            $students_map[$userid] = (object)[
                'id' => $userid,
                'fullname' => $student_fullname,
            ];
        }
        $student_ids = array_keys($students_map);
        $enrol_times = analytics_helper::get_student_enrol_times($courseid, $student_ids);

        // Fallback điểm sổ điểm khóa học (chỉ dùng khi khóa không có quiz/assign có thang điểm).
        $grade_sql = "SELECT gg.userid, gg.finalgrade, gi.grademax
                        FROM {grade_grades} gg
                        JOIN {grade_items} gi ON gi.id = gg.itemid
                       WHERE gi.courseid = :courseid
                         AND gi.itemtype = 'course'";
        $all_course_grades = $DB->get_records_sql($grade_sql, ['courseid' => $courseid]);
        $course_gradebook_by_user = [];
        foreach ($all_course_grades as $rec) {
            if (!is_null($rec->finalgrade) && (float)$rec->grademax > 0) {
                $course_gradebook_by_user[(int)$rec->userid] = round(((float)$rec->finalgrade / (float)$rec->grademax) * 100.0, 2);
            }
        }

        // 2. Truy cập gần nhất & cờ ân hạn đầu khóa/mới ghi danh.
        $lastaccess = $DB->get_field('user_lastaccess', 'timeaccess', ['courseid' => $courseid, 'userid' => $userid]);
        $inactivity = analytics_helper::compute_inactivity(
            $now,
            ($lastaccess === false || empty($lastaccess)) ? null : (int)$lastaccess,
            $course_startdate,
            $enrol_times[$userid] ?? 0
        );
        $never_accessed = $inactivity['never_accessed'];
        $days_inactive = $inactivity['days_inactive'];
        $in_grace_period = $inactivity['in_grace_period'];

        // Bộ tích lũy đồng bộ với analyze_course_progress cho cả lớp (để tính class_avg chính xác) và riêng $userid.
        $scope_counts = [
            'closed' => 0,
            'open' => 0,
            'due_soon' => 0,
            'upcoming' => 0,
            'no_deadline' => 0,
        ];
        $activity_time_by_cmid = [];
        $has_any_graded_activity_def = false;
        $total_activities = 0;

        $earned_by_user = array_fill_keys($student_ids, 0.0);
        $max_by_user = array_fill_keys($student_ids, 0.0);
        $participated_all_by_user = array_fill_keys($student_ids, 0);

        $student_due_activities = 0;
        $student_completed_due = 0;
        $student_graded_count = 0;
        $student_submitted_ungraded = 0;
        $missed_count = 0;
        $late_count = 0;

        // 3. Chi tiết Quiz (Time-Aware + loại trừ GV khỏi class_avg + lọc preview=0).
        $quiz_sql = "SELECT q.id, q.name, q.timeopen, q.timeclose, q.sumgrades, q.grade,
                            cm.id AS cmid, cm.completionexpected,
                            cm.availability AS cm_availability,
                            cs.availability AS section_availability
                       FROM {quiz} q
                       JOIN {course_modules} cm ON cm.instance = q.id AND cm.course = q.course
                       JOIN {modules} m ON m.id = cm.module
                  LEFT JOIN {course_sections} cs ON cs.id = cm.section
                      WHERE q.course = :courseid
                        AND m.name = 'quiz'
                        AND cm.visible = 1
                        AND cm.deletioninprogress = 0
                        AND (cs.visible IS NULL OR cs.visible = 1)
                   ORDER BY cm.id ASC";
        $quizzes = $DB->get_records_sql($quiz_sql, ['courseid' => $courseid]);
        $quiz_overrides = analytics_helper::get_user_quiz_overrides(array_keys($quizzes));
        $quiz_data = [];

        foreach ($quizzes as $q) {
            $total_activities++;
            $max_grade = ((float)$q->grade > 0) ? (float)$q->grade : (float)$q->sumgrades;
            if ($max_grade > 0) {
                $has_any_graded_activity_def = true;
            }

            $avail_from = max(
                analytics_helper::extract_availability_from_date($q->cm_availability ?? null),
                analytics_helper::extract_availability_from_date($q->section_availability ?? null)
            );
            $base_time = analytics_helper::classify_activity_time_status(
                $now,
                (int)$q->timeopen,
                (int)$q->timeclose,
                (int)$q->completionexpected,
                $avail_from
            );
            $scope_counts[$base_time['time_status']]++;
            $activity_time_by_cmid[(int)$q->cmid] = $base_time;

            $q_all_grades = $DB->get_records('quiz_grades', ['quiz' => $q->id], '', 'userid, grade');
            $att_all_sql = "SELECT userid,
                                   MAX(CASE WHEN state = 'finished' THEN 1 ELSE 0 END) AS has_finished
                              FROM {quiz_attempts}
                             WHERE quiz = :quizid
                               AND preview = 0
                          GROUP BY userid";
            $q_all_attempts = $DB->get_records_sql($att_all_sql, ['quizid' => $q->id]);

            // Tính điểm TB lớp trên quiz này (chỉ học viên active) và tích lũy điểm hiệu dụng của từng học viên
            $q_class_pcts = [];
            foreach ($students_map as $uid => $unused) {
                $ov = $quiz_overrides[(int)$q->id][$uid] ?? null;
                if ($ov !== null) {
                    $u_open = !is_null($ov->timeopen) ? (int)$ov->timeopen : (int)$q->timeopen;
                    $u_close = !is_null($ov->timeclose) ? (int)$ov->timeclose : (int)$q->timeclose;
                    $u_time = analytics_helper::classify_activity_time_status(
                        $now,
                        $u_open,
                        $u_close,
                        (int)$q->completionexpected,
                        $avail_from
                    );
                } else {
                    $u_time = $base_time;
                }
                $u_closed = ($u_time['time_status'] === 'closed');
                $u_due = $u_time['effective_due'];
                $u_enrolled_after_due = ($u_closed && $u_due > 0 && ($enrol_times[$uid] ?? 0) > $u_due);

                $g_rec = $q_all_grades[$uid] ?? null;
                $has_g = ($g_rec && !is_null($g_rec->grade));
                $has_fin = isset($q_all_attempts[$uid]) && ((int)$q_all_attempts[$uid]->has_finished === 1);

                if ($has_fin || $has_g) {
                    $participated_all_by_user[$uid]++;
                    if ($has_g && $max_grade > 0) {
                        $earned = max(0.0, (float)$g_rec->grade);
                        $q_class_pcts[] = ($earned / $max_grade) * 100.0;
                        $earned_by_user[$uid] += $earned;
                        $max_by_user[$uid] += $max_grade;
                    }
                } elseif ($u_closed && !$u_enrolled_after_due && $max_grade > 0) {
                    $max_by_user[$uid] += $max_grade;
                }
            }
            $q_class_avg = !empty($q_class_pcts) ? round(array_sum($q_class_pcts) / count($q_class_pcts), 1) : null;

            // Xử lý chi tiết riêng cho học viên $userid
            $u_ov = $quiz_overrides[(int)$q->id][$userid] ?? null;
            if ($u_ov !== null) {
                $u_open = !is_null($u_ov->timeopen) ? (int)$u_ov->timeopen : (int)$q->timeopen;
                $u_close = !is_null($u_ov->timeclose) ? (int)$u_ov->timeclose : (int)$q->timeclose;
                $u_time = analytics_helper::classify_activity_time_status(
                    $now,
                    $u_open,
                    $u_close,
                    (int)$q->completionexpected,
                    $avail_from
                );
            } else {
                $u_time = $base_time;
            }
            $u_status = $u_time['time_status'];
            $u_open_ts = $u_time['effective_open'];
            $u_due_ts = $u_time['effective_due'];
            $is_closed = ($u_status === 'closed');
            $enrolled_after_due = ($is_closed && $u_due_ts > 0 && ($enrol_times[$userid] ?? 0) > $u_due_ts);

            $attempts = $DB->get_records(
                'quiz_attempts',
                ['quiz' => $q->id, 'userid' => $userid, 'preview' => 0],
                'attempt DESC',
                'id, uniqueid, state, timefinish'
            );
            $attempts_count = count($attempts);
            $latest_finished = null;
            foreach ($attempts as $att) {
                if ($att->state === 'finished') {
                    $latest_finished = $att;
                    break;
                }
            }

            $g_rec = $q_all_grades[$userid] ?? null;
            $has_grade_val = ($g_rec && !is_null($g_rec->grade));

            $score_val = null;
            $pct_val = null;
            $timeliness = 'open';
            $ts_val = ($u_due_ts > 0) ? $u_due_ts : null;

            if ($has_grade_val) {
                $score_val = round(max(0.0, (float)$g_rec->grade), 2);
                $pct_val = ($max_grade > 0) ? round(($score_val / $max_grade) * 100.0, 1) : null;
                $status = "Điểm: {$score_val}" . ($max_grade > 0 ? "/{$max_grade}" : '');
                if ($max_grade > 0) {
                    $student_graded_count++;
                }
                if ($is_closed) {
                    $student_due_activities++;
                    $student_completed_due++;
                }
                if ($latest_finished && $u_due_ts > 0 && (int)$latest_finished->timefinish > $u_due_ts) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'on_time';
                }
                if ($latest_finished) {
                    $ts_val = (int)$latest_finished->timefinish;
                }
            } elseif ($latest_finished) {
                $status = 'Đã nộp (Chưa chấm)';
                if ($max_grade > 0) {
                    $student_submitted_ungraded++;
                }
                if ($is_closed) {
                    $student_due_activities++;
                    $student_completed_due++;
                }
                if ($u_due_ts > 0 && (int)$latest_finished->timefinish > $u_due_ts) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'submitted_ungraded';
                }
                $ts_val = (int)$latest_finished->timefinish;
            } elseif ($is_closed && !$enrolled_after_due) {
                $status = 'Bỏ lỡ (Quá hạn)';
                $timeliness = 'missed';
                $student_due_activities++;
                $missed_count++;
            } elseif ($is_closed && $enrolled_after_due) {
                $status = 'Đóng trước khi ghi danh';
                $timeliness = 'upcoming';
                $u_status = 'upcoming';
            } elseif ($u_status === 'upcoming') {
                $status = 'Chưa mở';
                $timeliness = 'upcoming';
            } elseif ($u_status === 'due_soon') {
                $status = 'Sắp hết hạn (' . analytics_helper::format_time_remaining($u_due_ts - $now) . ')';
                $timeliness = 'open';
            } elseif ($u_status === 'open') {
                $status = 'Đang mở (' . analytics_helper::format_time_remaining($u_due_ts - $now) . ')';
                $timeliness = 'open';
            } else {
                $status = 'Mở tự do (Không giới hạn hạn nộp)';
                $timeliness = 'open';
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
                'time_status' => $u_status,
                'open_time' => ($u_open_ts > 0) ? $u_open_ts : null,
                'due_time' => ($u_due_ts > 0) ? $u_due_ts : null,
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

        // 4. Chi tiết Assignment (Time-Aware + loại trừ GV khỏi class_avg).
        $assign_sql = "SELECT a.id, a.name, a.allowsubmissionsfromdate, a.duedate, a.cutoffdate, a.grade,
                              cm.id AS cmid, cm.completionexpected,
                              cm.availability AS cm_availability,
                              cs.availability AS section_availability
                         FROM {assign} a
                         JOIN {course_modules} cm ON cm.instance = a.id AND cm.course = a.course
                         JOIN {modules} m ON m.id = cm.module
                    LEFT JOIN {course_sections} cs ON cs.id = cm.section
                        WHERE a.course = :courseid
                          AND m.name = 'assign'
                          AND cm.visible = 1
                          AND cm.deletioninprogress = 0
                          AND (cs.visible IS NULL OR cs.visible = 1)
                     ORDER BY cm.id ASC";
        $assignments = $DB->get_records_sql($assign_sql, ['courseid' => $courseid]);
        $assign_overrides = analytics_helper::get_user_assign_overrides(array_keys($assignments));
        $assign_data = [];

        foreach ($assignments as $a) {
            $total_activities++;
            $max_grade = (float)$a->grade;
            if ($max_grade > 0) {
                $has_any_graded_activity_def = true;
            }

            $avail_from = max(
                analytics_helper::extract_availability_from_date($a->cm_availability ?? null),
                analytics_helper::extract_availability_from_date($a->section_availability ?? null)
            );
            $base_time = analytics_helper::classify_activity_time_status(
                $now,
                (int)$a->allowsubmissionsfromdate,
                (int)$a->duedate,
                (int)$a->completionexpected,
                $avail_from
            );
            $scope_counts[$base_time['time_status']]++;
            $activity_time_by_cmid[(int)$a->cmid] = $base_time;

            $a_grade_rows = $DB->get_records(
                'assign_grades',
                ['assignment' => $a->id],
                'attemptnumber ASC, id ASC',
                'id, userid, grade'
            );
            $a_all_grades = [];
            foreach ($a_grade_rows as $gr) {
                $a_all_grades[(int)$gr->userid] = $gr;
            }
            $a_all_subs = $DB->get_records('assign_submission', ['assignment' => $a->id, 'latest' => 1], '', 'userid, status, timemodified');

            $a_class_pcts = [];
            foreach ($students_map as $uid => $unused) {
                $ov = $assign_overrides[(int)$a->id][$uid] ?? null;
                if ($ov !== null) {
                    $u_open = !is_null($ov->allowsubmissionsfromdate) ? (int)$ov->allowsubmissionsfromdate : (int)$a->allowsubmissionsfromdate;
                    $u_due_raw = !is_null($ov->duedate) ? (int)$ov->duedate : (int)$a->duedate;
                    $u_time = analytics_helper::classify_activity_time_status(
                        $now,
                        $u_open,
                        $u_due_raw,
                        (int)$a->completionexpected,
                        $avail_from
                    );
                } else {
                    $u_time = $base_time;
                }
                $u_closed = ($u_time['time_status'] === 'closed');
                $u_due = $u_time['effective_due'];
                $u_enrolled_after_due = ($u_closed && $u_due > 0 && ($enrol_times[$uid] ?? 0) > $u_due);

                $g_rec = $a_all_grades[$uid] ?? null;
                $sub_rec = $a_all_subs[$uid] ?? null;
                $has_valid_g = ($g_rec && !is_null($g_rec->grade) && (float)$g_rec->grade >= 0);
                $is_sub = ($sub_rec && $sub_rec->status === 'submitted');

                if ($is_sub || $has_valid_g) {
                    $participated_all_by_user[$uid]++;
                    if ($has_valid_g && $max_grade > 0) {
                        $earned = max(0.0, (float)$g_rec->grade);
                        $a_class_pcts[] = ($earned / $max_grade) * 100.0;
                        $earned_by_user[$uid] += $earned;
                        $max_by_user[$uid] += $max_grade;
                    }
                } elseif ($u_closed && !$u_enrolled_after_due && $max_grade > 0) {
                    $max_by_user[$uid] += $max_grade;
                }
            }
            $a_class_avg = !empty($a_class_pcts) ? round(array_sum($a_class_pcts) / count($a_class_pcts), 1) : null;

            // Chi tiết cho học viên $userid
            $u_ov = $assign_overrides[(int)$a->id][$userid] ?? null;
            if ($u_ov !== null) {
                $u_open = !is_null($u_ov->allowsubmissionsfromdate) ? (int)$u_ov->allowsubmissionsfromdate : (int)$a->allowsubmissionsfromdate;
                $u_due_raw = !is_null($u_ov->duedate) ? (int)$u_ov->duedate : (int)$a->duedate;
                $u_time = analytics_helper::classify_activity_time_status(
                    $now,
                    $u_open,
                    $u_due_raw,
                    (int)$a->completionexpected,
                    $avail_from
                );
            } else {
                $u_time = $base_time;
            }
            $u_status = $u_time['time_status'];
            $u_open_ts = $u_time['effective_open'];
            $u_due_ts = $u_time['effective_due'];
            $is_closed = ($u_status === 'closed');
            $enrolled_after_due = ($is_closed && $u_due_ts > 0 && ($enrol_times[$userid] ?? 0) > $u_due_ts);

            $g_rec = $a_all_grades[$userid] ?? null;
            $sub = $a_all_subs[$userid] ?? null;
            $substatus = $sub ? $sub->status : null;
            $has_valid_grade = ($g_rec && !is_null($g_rec->grade) && (float)$g_rec->grade >= 0);

            $score_val = null;
            $pct_val = null;
            $timeliness = 'open';
            $ts_val = ($u_due_ts > 0) ? $u_due_ts : null;

            if ($has_valid_grade) {
                $score_val = round(max(0.0, (float)$g_rec->grade), 2);
                $pct_val = ($max_grade > 0) ? round(($score_val / $max_grade) * 100.0, 1) : null;
                $status = "Điểm: {$score_val}" . ($max_grade > 0 ? "/{$max_grade}" : '');
                if ($max_grade > 0) {
                    $student_graded_count++;
                }
                if ($is_closed) {
                    $student_due_activities++;
                    $student_completed_due++;
                }
                if ($sub && $u_due_ts > 0 && (int)$sub->timemodified > $u_due_ts) {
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
                if ($max_grade > 0) {
                    $student_submitted_ungraded++;
                }
                if ($is_closed) {
                    $student_due_activities++;
                    $student_completed_due++;
                }
                if ($u_due_ts > 0 && (int)$sub->timemodified > $u_due_ts) {
                    $timeliness = 'late';
                    $late_count++;
                } else {
                    $timeliness = 'submitted_ungraded';
                }
                $ts_val = (int)$sub->timemodified;
            } elseif ($is_closed && !$enrolled_after_due) {
                $status = 'Bỏ lỡ (Quá hạn)';
                $timeliness = 'missed';
                $student_due_activities++;
                $missed_count++;
            } elseif ($is_closed && $enrolled_after_due) {
                $status = 'Đóng trước khi ghi danh';
                $timeliness = 'upcoming';
                $u_status = 'upcoming';
            } elseif ($u_status === 'upcoming') {
                $status = 'Chưa mở';
                $timeliness = 'upcoming';
            } elseif ($u_status === 'due_soon') {
                $status = 'Sắp hết hạn (' . analytics_helper::format_time_remaining($u_due_ts - $now) . ')';
                $timeliness = 'open';
            } elseif ($u_status === 'open') {
                $status = 'Đang mở (' . analytics_helper::format_time_remaining($u_due_ts - $now) . ')';
                $timeliness = 'open';
            } else {
                $status = 'Mở tự do (Không giới hạn hạn nộp)';
                $timeliness = 'open';
            }

            $assign_data[] = [
                'name' => $a->name,
                'status' => $status,
                'activity_type' => 'assign',
                'time_status' => $u_status,
                'open_time' => ($u_open_ts > 0) ? $u_open_ts : null,
                'due_time' => ($u_due_ts > 0) ? $u_due_ts : null,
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

        // 5. Tính điểm hiệu dụng của học viên & điểm TB lớp đồng nhất với analyze_course_progress.
        $class_grade_pcts = [];
        $student_course_grade_pct = null;
        foreach ($students_map as $uid => $unused) {
            if ($max_by_user[$uid] > 0.0) {
                $pct = round(($earned_by_user[$uid] / $max_by_user[$uid]) * 100.0, 2);
            } elseif (!$has_any_graded_activity_def && isset($course_gradebook_by_user[$uid])) {
                $pct = $course_gradebook_by_user[$uid];
            } else {
                $pct = null;
            }
            if ($uid === $userid) {
                $student_course_grade_pct = $pct;
            }
            if ($pct !== null) {
                $class_grade_pcts[] = $pct;
            }
        }
        $course_avg_percent = !empty($class_grade_pcts)
            ? round(array_sum($class_grade_pcts) / count($class_grade_pcts), 2)
            : null;

        // 6. Tỷ lệ hoàn thành nhận thức thời gian (đồng nhất với analyze_course_progress).
        $comp_info = analytics_helper::compute_time_aware_completion(
            $courseid,
            $students_map,
            $now,
            $activity_time_by_cmid,
            $enrol_times
        );
        $completion_tracking_enabled = $comp_info['enabled'];
        if ($completion_tracking_enabled) {
            $completion_percent = $comp_info['completion_by_user'][$userid] ?? 0.0;
            $overall_completion_percent = $comp_info['overall_completion_by_user'][$userid] ?? 0.0;
            $has_completion_baseline = $comp_info['has_baseline_by_user'][$userid] ?? false;
        } else {
            $overall_completion_percent = ($total_activities > 0)
                ? min(100.0, round(($participated_all_by_user[$userid] / $total_activities) * 100.0, 1))
                : 0.0;
            $self_paced_median = analytics_helper::compute_median(array_values($participated_all_by_user));
            if ($student_due_activities > 0) {
                $completion_percent = min(100.0, round(($student_completed_due / $student_due_activities) * 100.0, 1));
                $has_completion_baseline = true;
            } elseif ($scope_counts['no_deadline'] > 0 && $self_paced_median >= 1.0) {
                $completion_percent = min(100.0, round(($participated_all_by_user[$userid] / $self_paced_median) * 100.0, 1));
                $has_completion_baseline = true;
            } else {
                $completion_percent = 0.0;
                $has_completion_baseline = false;
            }
        }

        $evaluation_scope = analytics_helper::build_evaluation_scope(
            $now,
            $course_startdate,
            $course_enddate,
            $scope_counts,
            ($student_course_grade_pct !== null || !empty($class_grade_pcts)),
            $has_completion_baseline
        );

        // 7. Lấy lịch sử snapshot của học viên.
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

        // 8. Gọi FastAPI /analyze/student.
        $payload = [
            'student_name' => $student_fullname,
            'course_name' => $course_name,
            'quizzes' => $quiz_data,
            'assignments' => $assign_data,
            'grade_percent' => $student_course_grade_pct,
            'completion_percent' => $completion_percent,
            'overall_completion_percent' => $overall_completion_percent,
            'has_completion_baseline' => $has_completion_baseline,
            'completion_tracking_enabled' => $completion_tracking_enabled,
            'days_inactive' => $days_inactive,
            'never_accessed' => $never_accessed,
            'in_grace_period' => $in_grace_period,
            'course_avg_percent' => $course_avg_percent,
            'missed_count' => $missed_count,
            'late_count' => $late_count,
            'due_activities' => $student_due_activities,
            'graded_activities_count' => $student_graded_count,
            'submitted_ungraded_count' => $student_submitted_ungraded,
            'evaluation_scope' => $evaluation_scope,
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
            'evaluation_basis' => (string)($rp['evaluation_basis'] ?? 'full'),
            'risk_reasons' => isset($rp['risk_reasons']) ? array_values((array)$rp['risk_reasons']) : [],
            'grade_percent' => array_key_exists('grade_percent', $rp) ? $rp['grade_percent'] : $student_course_grade_pct,
            'class_avg_percent' => array_key_exists('class_avg_percent', $rp) ? $rp['class_avg_percent'] : $course_avg_percent,
            'completion_percent' => (float)($rp['completion_percent'] ?? $completion_percent),
            'overall_completion_percent' => array_key_exists('overall_completion_percent', $rp) ? $rp['overall_completion_percent'] : $overall_completion_percent,
            'has_completion_baseline' => (bool)($rp['has_completion_baseline'] ?? $has_completion_baseline),
            'days_inactive' => (int)($rp['days_inactive'] ?? $days_inactive),
            'never_accessed' => (bool)($rp['never_accessed'] ?? $never_accessed),
            'in_grace_period' => (bool)($rp['in_grace_period'] ?? $in_grace_period),
            'trend_slope' => (float)($rp['trend_slope'] ?? 0.0),
            'due_activities' => (int)($rp['due_activities'] ?? $student_due_activities),
            'submitted_ungraded_count' => (int)($rp['submitted_ungraded_count'] ?? $student_submitted_ungraded),
        ];

        $recommended_docs = isset($res_obj->recommended_docs) ? array_map(function($d) {
            return (array)$d;
        }, $res_obj->recommended_docs) : [];

        $ret_scope = isset($res_obj->evaluation_scope) ? array_merge($evaluation_scope, (array)$res_obj->evaluation_scope) : $evaluation_scope;

        return [
            'response' => $res_obj->response ?? '',
            'risk_profile' => $risk_profile,
            'recommended_docs' => $recommended_docs,
            'trend_history' => $previous_snapshots,
            'evaluation_scope' => $ret_scope,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'response' => new external_value(PARAM_RAW, 'Phản hồi HTML phân tích học viên'),
            'risk_profile' => new external_single_structure([
                'risk_score' => new external_value(PARAM_INT, 'Điểm rủi ro 0-100'),
                'risk_tier' => new external_value(PARAM_RAW, 'high | medium | low'),
                'ml_probability' => new external_value(PARAM_FLOAT, 'Xác suất ML'),
                'evaluation_basis' => new external_value(PARAM_RAW, 'full | early_graded | engagement_only'),
                'risk_reasons' => new external_multiple_structure(new external_value(PARAM_RAW, 'Lý do rủi ro')),
                'grade_percent' => new external_value(PARAM_FLOAT, 'Điểm học viên (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                'class_avg_percent' => new external_value(PARAM_FLOAT, 'Điểm TB lớp (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                'completion_percent' => new external_value(PARAM_FLOAT, 'Hoàn thành theo tiến độ đến hạn (%)'),
                'overall_completion_percent' => new external_value(PARAM_FLOAT, 'Hoàn thành tổng lộ trình toàn khóa (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                'has_completion_baseline' => new external_value(PARAM_BOOL, 'Đã có mốc hoàn thành kỳ vọng hay chưa'),
                'days_inactive' => new external_value(PARAM_INT, 'Số ngày không truy cập'),
                'never_accessed' => new external_value(PARAM_BOOL, 'Chưa từng truy cập'),
                'in_grace_period' => new external_value(PARAM_BOOL, 'Đang trong thời gian ân hạn đầu khóa/mới ghi danh'),
                'trend_slope' => new external_value(PARAM_FLOAT, 'Độ dốc xu hướng'),
                'due_activities' => new external_value(PARAM_INT, 'Số hoạt động đã đến hạn của học viên'),
                'submitted_ungraded_count' => new external_value(PARAM_INT, 'Số bài đã nộp đang chờ giảng viên chấm'),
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
            'evaluation_scope' => new external_single_structure([
                'evaluated_at' => new external_value(PARAM_INT, 'Thời điểm đánh giá', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_startdate' => new external_value(PARAM_INT, 'Ngày bắt đầu khóa', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_enddate' => new external_value(PARAM_INT, 'Ngày kết thúc khóa', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_elapsed_percent' => new external_value(PARAM_FLOAT, '% thời gian khóa học đã trôi qua', VALUE_REQUIRED, null, NULL_ALLOWED),
                'total_activities' => new external_value(PARAM_INT, 'Tổng số quiz/assign'),
                'due_activities' => new external_value(PARAM_INT, 'Số bài đã đóng/đến hạn'),
                'open_activities' => new external_value(PARAM_INT, 'Số bài đang mở còn nhiều thời gian'),
                'due_soon_activities' => new external_value(PARAM_INT, 'Số bài sắp hết hạn'),
                'upcoming_activities' => new external_value(PARAM_INT, 'Số bài chưa mở'),
                'no_deadline_activities' => new external_value(PARAM_INT, 'Số bài không giới hạn hạn nộp'),
                'has_graded_data' => new external_value(PARAM_BOOL, 'Có dữ liệu điểm hay chưa'),
                'has_completion_baseline' => new external_value(PARAM_BOOL, 'Có mốc hoàn thành hay chưa'),
                'assessment_maturity' => new external_value(PARAM_RAW, 'pre_start | no_due_activities | early | mid | mature'),
            ]),
        ]);
    }
}
