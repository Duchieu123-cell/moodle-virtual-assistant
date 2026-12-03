<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class send_message extends external_api {
    /**
     * Làm sạch chuỗi UTF-8 hợp lệ và loại bỏ ký tự NUL.
     *
     * @param string $text
     * @return string
     */
    private static function sanitize_utf8(string $text): string {
        $clean = \fix_utf8($text);
        return str_replace("\0", '', $clean);
    }

    /**
     * Loại bỏ ký tự Unicode 4-byte (emoji U+10000..U+10FFFF) dùng khi bảng MySQL chỉ hỗ trợ utf8/utf8mb3.
     *
     * @param string $text
     * @return string
     */
    private static function strip_4byte_utf8(string $text): string {
        $stripped = preg_replace('/[\x{10000}-\x{10FFFF}]/u', '', $text);
        return $stripped === null ? $text : $stripped;
    }

    /**
     * Kiểm tra kết nối DB hiện tại có hỗ trợ đầy đủ Unicode 4-byte (utf8mb4) hay không.
     *
     * @return bool
     */
    private static function db_supports_4byte_utf8(): bool {
        global $DB;

        if ($DB->get_dbfamily() !== 'mysql') {
            return true;
        }
        if (method_exists($DB, 'get_dbcollation')) {
            $collation = (string)$DB->get_dbcollation();
            return stripos($collation, 'utf8mb4') !== false;
        }
        return true;
    }

    /**
     * Chuẩn hóa văn bản trước khi ghi DB (chủ động lọc 4-byte nếu DB MySQL không phải utf8mb4).
     *
     * @param string $text
     * @return string
     */
    private static function prepare_db_text(string $text): string {
        $clean = self::sanitize_utf8($text);
        if (!self::db_supports_4byte_utf8()) {
            $clean = self::strip_4byte_utf8($clean);
        }
        return $clean;
    }

    /**
     * Rút gọn an toàn URL (đặc biệt là Moodle pluginfile.php tiếng Việt bị percent-encode) về <= 255 ký tự.
     * Trả về null nếu URL rỗng hoặc không thể vừa cột CHAR(255) mà không làm hỏng link.
     *
     * @param string $url
     * @return string|null
     */
    private static function compact_url_for_varchar255(string $url): ?string {
        $clean = trim(self::sanitize_utf8($url));
        if ($clean === '') {
            return null;
        }
        if (\core_text::strlen($clean) <= 255) {
            return $clean;
        }

        // Giải mã percent-encoded UTF-8 (mỗi ký tự tiếng Việt 6-9 byte về 1 ký tự Unicode), giữ %20 cho dấu cách.
        $decoded = self::sanitize_utf8(rawurldecode($clean));
        if (preg_match('/[\x00-\x1F\x7F]/', $decoded)) {
            return null;
        }
        $candidate = str_replace(' ', '%20', $decoded);
        if (\core_text::strlen($candidate) <= 255) {
            return $candidate;
        }

        return null;
    }

    /**
     * Ghi 1 bản ghi vào DB kèm lớp dự phòng lọc ký tự 4-byte nếu bảng thực tế trên MySQL vẫn là utf8mb3.
     *
     * @param string $table
     * @param \stdClass $record
     * @param array $text_fields
     * @return int
     */
    private static function insert_record_safe(string $table, \stdClass $record, array $text_fields = []): int {
        global $DB;

        $to_insert = clone $record;
        foreach ($text_fields as $field) {
            if (isset($to_insert->$field)) {
                $to_insert->$field = self::prepare_db_text((string)$to_insert->$field);
            }
        }

        try {
            return (int)$DB->insert_record($table, $to_insert);
        } catch (\dml_write_exception $e) {
            $fallback = clone $to_insert;
            $changed = false;
            foreach ($text_fields as $field) {
                if (isset($fallback->$field)) {
                    $orig = (string)$fallback->$field;
                    $stripped = self::strip_4byte_utf8($orig);
                    if ($stripped !== $orig) {
                        $fallback->$field = $stripped;
                        $changed = true;
                    }
                }
            }

            if ($changed) {
                debugging(
                    "local_mychatbot send_message: fallback stripped 4-byte UTF-8 while inserting into {$table} " .
                    "(consider running admin/cli/mysql_collation.php --collation=utf8mb4_unicode_ci): " .
                    $e->getMessage(),
                    DEBUG_DEVELOPER
                );
                return (int)$DB->insert_record($table, $fallback);
            }

            throw $e;
        }
    }

    /**
     * Tạo cuộc trò chuyện mới và lưu tin nhắn đầu tiên trong 1 transaction (có fallback 4-byte UTF-8).
     *
     * @param int $userid
     * @param string $title
     * @param string $usermessage
     * @param string $botresponse
     * @param int $timecreated
     * @return array [conversationid, historyid, saved_title]
     */
    private static function save_new_conversation_and_history(
        int $userid,
        string $title,
        string $usermessage,
        string $botresponse,
        int $timecreated
    ): array {
        global $DB;

        $write = static function (string $t, string $u, string $b) use ($DB, $userid, $timecreated): array {
            $transaction = $DB->start_delegated_transaction();
            try {
                $newtitle = new \stdClass();
                $newtitle->userid = $userid;
                $newtitle->title = $t;
                $newtitle->timecreated = $timecreated;
                $conversationid = (int)$DB->insert_record('local_mychatbot_conversation_titles', $newtitle);

                $history = new \stdClass();
                $history->conversationid = $conversationid;
                $history->usermessage = $u;
                $history->botresponse = $b;
                $history->timecreated = $timecreated;
                $historyid = (int)$DB->insert_record('local_mychatbot_conversation_history', $history);

                $transaction->allow_commit();
                return [$conversationid, $historyid, $t];
            } catch (\Throwable $e) {
                $transaction->rollback($e);
            }
        };

        $clean_title = trim(self::prepare_db_text($title));
        if ($clean_title === '') {
            $clean_title = 'Cuộc trò chuyện mới';
        }
        $clean_title = \core_text::substr($clean_title, 0, 255);
        $clean_user = self::prepare_db_text($usermessage);
        $clean_bot = self::prepare_db_text($botresponse);

        try {
            return $write($clean_title, $clean_user, $clean_bot);
        } catch (\dml_write_exception $e) {
            $fb_title = trim(self::strip_4byte_utf8($clean_title));
            if ($fb_title === '') {
                $fb_title = 'Cuộc trò chuyện mới';
            }
            $fb_title = \core_text::substr($fb_title, 0, 255);
            $fb_user = self::strip_4byte_utf8($clean_user);
            $fb_bot = self::strip_4byte_utf8($clean_bot);

            if ($fb_title !== $clean_title || $fb_user !== $clean_user || $fb_bot !== $clean_bot) {
                debugging(
                    'local_mychatbot send_message: retrying new conversation write after stripping 4-byte UTF-8 ' .
                    '(consider running admin/cli/mysql_collation.php --collation=utf8mb4_unicode_ci): ' .
                    $e->getMessage(),
                    DEBUG_DEVELOPER
                );
                return $write($fb_title, $fb_user, $fb_bot);
            }

            throw $e;
        }
    }

    /**
     * Lưu các nguồn tài liệu RAG (file PDF & web) an toàn, cô lập lỗi từng dòng để không làm hỏng phiên chat.
     * Trả về cặp mảng đã chuẩn hóa [normalized_fileinfos, normalized_websearchinfos] khớp execute_returns().
     *
     * @param int $historyid
     * @param array $raw_fileinfos
     * @param array $raw_websearchinfos
     * @return array
     */
    private static function save_rag_references(int $historyid, array $raw_fileinfos, array $raw_websearchinfos): array {
        $normalized_files = [];
        foreach ($raw_fileinfos as $fileinfo) {
            if (!is_object($fileinfo)) {
                continue;
            }
            $filename = trim(self::sanitize_utf8((string)($fileinfo->filename ?? '')));
            if ($filename === '') {
                $filename = 'Tài liệu';
            }
            $fileurl = trim(self::sanitize_utf8((string)($fileinfo->fileurl ?? '')));
            $pagenumber = isset($fileinfo->pagenumber) ? (int)$fileinfo->pagenumber : 0;

            if ($fileurl !== '') {
                $normalized_files[] = [
                    'filename'   => $filename,
                    'fileurl'    => $fileurl,
                    'pagenumber' => $pagenumber,
                ];
            }

            $db_fileurl = self::compact_url_for_varchar255($fileurl);
            if ($db_fileurl === null) {
                debugging(
                    'local_mychatbot send_message: skipped saving rag_file_references because fileurl is empty or exceeds 255 chars.',
                    DEBUG_DEVELOPER
                );
                continue;
            }

            $db_filename = \core_text::substr($filename, 0, 255);
            try {
                $new_record = new \stdClass();
                $new_record->historyid = $historyid;
                $new_record->filename = $db_filename;
                $new_record->fileurl = $db_fileurl;
                $new_record->pagenumber = $pagenumber;
                self::insert_record_safe('local_mychatbot_rag_file_references', $new_record, ['filename', 'fileurl']);
            } catch (\Throwable $e) {
                debugging(
                    'local_mychatbot send_message: failed to insert rag_file_references: ' . $e->getMessage(),
                    DEBUG_DEVELOPER
                );
            }
        }

        $normalized_webs = [];
        foreach ($raw_websearchinfos as $webinfo) {
            if (!is_object($webinfo)) {
                continue;
            }
            $title = trim(self::sanitize_utf8((string)($webinfo->title ?? '')));
            if ($title === '') {
                $title = 'Nguồn tham khảo';
            }
            $url = trim(self::sanitize_utf8((string)($webinfo->url ?? '')));

            if ($url !== '') {
                $normalized_webs[] = [
                    'title' => $title,
                    'url'   => $url,
                ];
            }

            $db_url = self::compact_url_for_varchar255($url);
            if ($db_url === null) {
                debugging(
                    'local_mychatbot send_message: skipped saving rag_web_references because url is empty or exceeds 255 chars.',
                    DEBUG_DEVELOPER
                );
                continue;
            }

            $db_title = \core_text::substr($title, 0, 255);
            try {
                $new_record = new \stdClass();
                $new_record->historyid = $historyid;
                $new_record->title = $db_title;
                $new_record->url = $db_url;
                self::insert_record_safe('local_mychatbot_rag_web_references', $new_record, ['title', 'url']);
            } catch (\Throwable $e) {
                debugging(
                    'local_mychatbot send_message: failed to insert rag_web_references: ' . $e->getMessage(),
                    DEBUG_DEVELOPER
                );
            }
        }

        return [$normalized_files, $normalized_webs];
    }

    /**
     * Gửi POST JSON chuẩn hóa tới FastAPI server.
     *
     * @param string $path
     * @param array $payload
     * @param int $timeout
     * @return mixed
     */
    private static function post_json_to_fastapi(string $path, array $payload, int $timeout = 60) {
        $base_url = trim((string)get_config('local_mychatbot', 'fastapi_url'));
        if ($base_url === '') {
            throw new \moodle_exception('FastAPI URL is not configured.');
        }

        $payload_json = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
        if ($payload_json === false) {
            throw new \moodle_exception('JSON encode error: ' . json_last_error_msg());
        }

        $endpoint = rtrim($base_url, '/') . $path;
        $ch = \curl_init();
        \curl_setopt($ch, CURLOPT_URL, $endpoint);
        \curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
        \curl_setopt($ch, CURLOPT_POST, true);
        \curl_setopt($ch, CURLOPT_POSTFIELDS, $payload_json);
        \curl_setopt($ch, CURLOPT_HTTPHEADER, [
            'Content-Type: application/json; charset=utf-8',
            'Content-Length: ' . strlen($payload_json),
            'Expect:',
        ]);
        \curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 10);
        \curl_setopt($ch, CURLOPT_TIMEOUT, $timeout);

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

        return json_decode($raw_response);
    }

    private static function process_query_request_module($sql_code, $postdata) {
        global $DB;

        $max_retries = 2;
        $query_result = [];
        $error_msg = '';
        $is_success = false;

        // BƯỚC 1: Lấy mã SQL và chạy thử (Lặp tối đa 2 lần để AI tự sửa lỗi nếu có)
        for ($i = 0; $i < $max_retries; $i++) {
            try {
                // Sử dụng Moodle $DB để chạy lệnh SELECT.
                // get_records_sql trả về mảng các Object chứa dữ liệu.
                $records = $DB->get_records_sql($sql_code);

                // Moodle trả về array các objects, ta chuyển thành array thuần túy để dễ gửi qua JSON
                if ($records) {
                    $query_result = array_values(array_map(function($item) {
                        return (array)$item;
                    }, $records));
                } else {
                    $query_result = []; // Không có data thì trả về mảng rỗng
                }

                $is_success = true;
                break; // Thành công thì thoát vòng lặp ngay lập tức

            } catch (\Throwable $e) {
                // Nếu DB báo lỗi (sai cú pháp, cột không tồn tại...), ta bắt lỗi
                // và lưu lại để gửi cho chatbot server sửa.
                $error_msg = $e->getMessage();
            }

            // Nếu có lỗi, ta gửi kèm mã SQL cũ và thông báo lỗi để AI sửa
            if ($error_msg !== '') {
                $postdata['previous_error_sql'] = $sql_code;
                $postdata['sql_error_msg'] = $error_msg;
            }

            $fix_response = self::post_json_to_fastapi('/fix_sql', $postdata, 45);
            if (is_object($fix_response)) {
                if (($fix_response->type ?? '') === 'query_response' && isset($fix_response->response)) {
                    return $fix_response;
                }
                if (isset($fix_response->sql_query) && is_string($fix_response->sql_query)) {
                    $sql_code = $fix_response->sql_query;
                }
            }
        }

        // BƯỚC 2: Gửi kết quả DB cho AI để dịch thành câu trả lời tự nhiên
        if ($is_success) {
            $answer_data = [
                'message'      => $postdata['message'],
                'sql_result'   => $query_result,
                'chat_history' => $postdata['chat_history'],
            ];

            $final_response = self::post_json_to_fastapi('/get_sql_answer', $answer_data, 45);
            if (is_object($final_response) && isset($final_response->response)) {
                return $final_response;
            }
        }

        // Nếu thử 2 lần vẫn lỗi hoặc phản hồi không hợp lệ, trả về object chuẩn giống response của FastAPI
        return (object)[
            'response' => '<p>Xin lỗi, hiện tại tôi đang gặp chút khó khăn kỹ thuật khi tra cứu hệ thống. Bạn vui lòng thử lại sau nhé!</p>',
        ];
    }

    private static function call_fastapi_post($postdata) {
        $response_object = self::post_json_to_fastapi('/chat', $postdata, 60);
        if (!is_object($response_object)) {
            throw new \moodle_exception('Invalid JSON response from FastAPI /chat.');
        }

        if (($response_object->type ?? '') === 'sql_response' && !empty($response_object->sql_query)) {
            return self::process_query_request_module(
                (string)$response_object->sql_query,
                $postdata
            );
        }

        return $response_object;
    }

    public static function execute_parameters() {
        return new external_function_parameters([
            'message'        => new external_value(PARAM_RAW, 'User message'),
            'conversationid' => new external_value(PARAM_INT, 'Conversation ID, 0 for new'),
            'timecreated'    => new external_value(PARAM_INT, 'Client timestamp'),
        ]);
    }

    public static function execute($message, $conversationid, $timecreated) {
        global $DB, $USER;

        $params = self::validate_parameters(self::execute_parameters(), [
            'message'        => $message,
            'conversationid' => $conversationid,
            'timecreated'    => $timecreated,
        ]);
        self::validate_context(\context_system::instance());

        $userid = (int)$USER->id;
        $message = self::sanitize_utf8((string)$params['message']);
        $conversationid = (int)$params['conversationid'];
        $timecreated = (int)$params['timecreated'];
        if ($timecreated <= 0) {
            $timecreated = time();
        } else if ($timecreated > 9999999999) {
            $timecreated = (int)floor($timecreated / 1000);
        }

        $enrolled_courses = enrol_get_users_courses($userid, true);
        $role = 'student';
        foreach ($enrolled_courses as $course) {
            $context = \context_course::instance($course->id);
            if (
                has_capability('moodle/grade:viewall', $context, $userid) ||
                has_capability('moodle/course:update', $context, $userid)
            ) {
                $role = 'teacher';
                break;
            }
        }

        // --- Logic tạo cuộc trò chuyện mới ---
        if ($conversationid === 0) {
            $postdata = [
                'message'      => $message,
                'user_id'      => $userid,
                'role'         => $role,
                'chat_history' => [], // Không có lịch sử chat
            ];

            $response_object = self::call_fastapi_post($postdata);
            if (!is_object($response_object) || !isset($response_object->response)) {
                throw new \moodle_exception('Invalid response from chatbot server.');
            }
            $bot_response = self::sanitize_utf8((string)$response_object->response);
            if ($bot_response === '') {
                $bot_response = '<p>Xin lỗi, tôi chưa nhận được nội dung phản hồi từ máy chủ AI. Vui lòng thử lại.</p>';
            }

            // Tiêu đề cho cuộc trò chuyện mới được chatbot FastAPI server trả về với key 'new_conversation_title'
            // fallback: nếu không có hoặc rỗng thì cắt an toàn UTF-8 lấy 40 ký tự đầu tiên của tin nhắn người dùng
            $new_title = '';
            if (isset($response_object->new_conversation_title)) {
                $raw_title = self::sanitize_utf8((string)$response_object->new_conversation_title);
                $new_title = trim((string)preg_replace('/\s+/u', ' ', $raw_title));
            }
            if ($new_title === '') {
                $clean_msg = trim((string)preg_replace('/\s+/u', ' ', $message));
                if (\core_text::strlen($clean_msg) > 40) {
                    $new_title = \core_text::substr($clean_msg, 0, 40) . '...';
                } else {
                    $new_title = $clean_msg !== '' ? $clean_msg : 'Cuộc trò chuyện mới';
                }
            }
            if (\core_text::strlen($new_title) > 255) {
                $new_title = \core_text::substr($new_title, 0, 252) . '...';
            }

            [$conversationid, $historyid, $saved_title] = self::save_new_conversation_and_history(
                $userid,
                $new_title,
                $message,
                $bot_response,
                $timecreated
            );

            $raw_fileinfos = (isset($response_object->fileinfos) && is_array($response_object->fileinfos))
                ? $response_object->fileinfos
                : [];
            $raw_websearchinfos = (isset($response_object->websearchinfos) && is_array($response_object->websearchinfos))
                ? $response_object->websearchinfos
                : [];

            [$normalized_files, $normalized_webs] = self::save_rag_references(
                $historyid,
                $raw_fileinfos,
                $raw_websearchinfos
            );

            return [
                'response'        => $bot_response,
                'newconversation' => ['id' => $conversationid, 'title' => $saved_title],
                'fileinfos'       => $normalized_files,
                'websearchinfos'  => $normalized_webs,
            ];
        }

        // (Bảo mật) Kiểm tra xem conversationid này có thuộc về user này không
        if (!$DB->record_exists('local_mychatbot_conversation_titles', ['id' => $conversationid, 'userid' => $userid])) {
            throw new \moodle_exception('Invalid conversation ID');
        }
        $chat_history = $DB->get_records(
            'local_mychatbot_conversation_history',
            ['conversationid' => $conversationid],
            'timecreated ASC, id ASC',
            'id, usermessage, botresponse'
        );
        $refactored_history = [];

        // Cắt lấy tối đa 2 phần tử cuối cùng (mới nhất) từ mảng lịch sử
        $recent_history = array_slice($chat_history, -2);

        foreach ($recent_history as $entry) {
            $refactored_history[] = [
                'user_message'     => (string)$entry->usermessage,
                'chatbot_response' => (string)$entry->botresponse,
            ];
        }
        $postdata = [
            'message'      => $message,
            'user_id'      => $userid,
            'role'         => $role,
            'chat_history' => $refactored_history,
        ];
        $response_object = self::call_fastapi_post($postdata);
        if (!is_object($response_object) || !isset($response_object->response)) {
            throw new \moodle_exception('Invalid response from chatbot server.');
        }
        $bot_response = self::sanitize_utf8((string)$response_object->response);
        if ($bot_response === '') {
            $bot_response = '<p>Xin lỗi, tôi chưa nhận được nội dung phản hồi từ máy chủ AI. Vui lòng thử lại.</p>';
        }

        // Lưu lịch sử chat
        $history = new \stdClass();
        $history->conversationid = $conversationid;
        $history->usermessage = $message;
        $history->botresponse = $bot_response;
        $history->timecreated = $timecreated;
        $historyid = self::insert_record_safe(
            'local_mychatbot_conversation_history',
            $history,
            ['usermessage', 'botresponse']
        );

        $raw_fileinfos = (isset($response_object->fileinfos) && is_array($response_object->fileinfos))
            ? $response_object->fileinfos
            : [];
        $raw_websearchinfos = (isset($response_object->websearchinfos) && is_array($response_object->websearchinfos))
            ? $response_object->websearchinfos
            : [];

        [$normalized_files, $normalized_webs] = self::save_rag_references(
            $historyid,
            $raw_fileinfos,
            $raw_websearchinfos
        );

        // Chuẩn bị dữ liệu trả về cho JS mặc định nếu không tạo cuộc trò chuyện mới
        return [
            'response'        => $bot_response,
            'newconversation' => ['id' => -1, 'title' => ''],
            'fileinfos'       => $normalized_files,
            'websearchinfos'  => $normalized_webs,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'response'        => new external_value(PARAM_RAW, 'Bot response text'),
            'newconversation' => new external_single_structure([
                'id'    => new external_value(PARAM_INT, 'New conversation ID'),
                'title' => new external_value(PARAM_RAW, 'New conversation title'),
            ]),
            'fileinfos'       => new external_multiple_structure(
                new external_single_structure([
                    'filename'   => new external_value(PARAM_RAW, 'File name'),
                    'fileurl'    => new external_value(PARAM_RAW, 'File URL'),
                    'pagenumber' => new external_value(PARAM_INT, 'Page number'),
                ])
            ),
            'websearchinfos'  => new external_multiple_structure(
                new external_single_structure([
                    'title' => new external_value(PARAM_RAW, 'Web search result title'),
                    'url'   => new external_value(PARAM_RAW, 'Web search result URL'),
                ])
            ),
        ]);
    }
}
