<?php
defined('MOODLE_INTERNAL') || die();

function local_mychatbot_before_standard_html_head() {
    global $PAGE, $USER;
    if (isloggedin() && !isguestuser()) {
        $cssurl = new moodle_url('/local/mychatbot/style.css');
        $PAGE->requires->css($cssurl);
    }
}

function local_mychatbot_before_footer() {
    global $PAGE, $CFG, $USER, $COURSE;
    if (isloggedin() && !isguestuser()) {
        $courseid = (!empty($PAGE->course->id) && (int)$PAGE->course->id > 1)
            ? (int)$PAGE->course->id
            : (!empty($COURSE->id) ? (int)$COURSE->id : 0);

        echo   '<div id="chatbot-container" class="no-before no-after d-none" data-courseid="' . $courseid . '">
                    <div class="chatbot-resize-handle chatbot-resize-left" data-resize="left" role="separator" aria-orientation="vertical" aria-label="Kéo để thay đổi chiều rộng" title="Kéo để thay đổi chiều rộng (nhấp đúp để đặt lại)"></div>
                    <div class="chatbot-resize-handle chatbot-resize-top" data-resize="top" role="separator" aria-orientation="horizontal" aria-label="Kéo để thay đổi chiều cao" title="Kéo để thay đổi chiều cao (nhấp đúp để đặt lại)"></div>
                    <div class="chatbot-resize-handle chatbot-resize-top-left" data-resize="top-left" aria-label="Kéo để co dãn kích thước" title="Kéo để co dãn kích thước (nhấp đúp để đặt lại)"></div>
                    <div id="sidebar-backdrop" class="d-none"></div>
                    <div id="chatbot-sidebar">
                        <div class="sidebar-header">
                            <span class="sidebar-header-title">
                                <i class="fa-solid fa-clock-rotate-left"></i> Lịch sử trò chuyện
                            </span>
                            <button type="button" id="sidebar-mobile-close" class="btn btn-icon-circle" title="Đóng lịch sử">
                                <i class="fa-solid fa-xmark"></i>
                            </button>
                        </div>
                        <div id="sidebar-empty" class="d-none">
                            <i id="chatbot-lightbulb" class="fa-solid fa-lightbulb text-primary bot-float"></i>
                            <p class="mb-2 font-weight-bold text-secondary small">
                                Bắt đầu trò chuyện với chatbot của bạn!
                            </p>
                            <div class="typing">
                                <span class="dot bg-primary"></span>
                                <span class="dot bg-primary"></span>
                                <span class="dot bg-primary"></span>
                            </div>
                        </div>
                        <div id="sidebar-content" class="d-none">
                        </div>
                    </div>

                    <div id="chat-main-content" class="d-flex flex-column">
                        <div id="chat-header">
                            <div class="chat-header-side">
                                <button id="sidebar-toggle-btn" class="btn btn-icon-circle" title="Lịch sử trò chuyện">
                                    <i class="icon fa fa-bars fa-fw m-0"></i>
                                </button>
                            </div>
                            <div class="chat-header-center">
                                <span class="chat-header-avatar">
                                    <i class="fa-solid fa-robot"></i>
                                </span>
                                <div class="chat-header-titles">
                                    <h5 id="chat-title" class="m-0 text-light">Moodle Chatbot</h5>
                                    <span class="chat-subtitle">Trợ lý học tập AI</span>
                                </div>
                            </div>
                            <div class="chat-header-side chat-header-side-right">
                                <button type="button" id="chatbot-theme-toggle-btn" class="btn btn-icon-circle" title="Chuyển sang giao diện tối" aria-label="Chuyển đổi giao diện sáng tối" aria-pressed="false">
                                    <i class="fa-solid fa-moon m-0"></i>
                                </button>
                                <button type="button" id="chatbot-expand-btn" class="btn btn-icon-circle" title="Phóng to khung chat" aria-label="Phóng to khung chat">
                                    <i class="fa-solid fa-expand m-0"></i>
                                </button>
                                <button id="chatbot-close-btn" class="btn btn-icon-circle" title="Đóng chatbot">
                                    <i class="icon fa fa-xmark fa-fw m-0"></i>
                                </button>
                            </div>
                        </div>

                        <div id="chat-window">
                        </div>

                        <div id="chat-input-area" class="position-relative">
                            <div id="quiz-options-container" class="quiz-options-panel d-none">
                                <div class="quiz-options-header">
                                    <div class="quiz-options-title">
                                        <div class="quiz-options-icon">
                                            <i class="fa-solid fa-wand-magic-sparkles"></i>
                                        </div>
                                        <div>
                                            <strong>Tạo câu hỏi Quiz bằng AI</strong>
                                            <p>Tải tài liệu PDF và/hoặc nhập chủ đề bên dưới</p>
                                        </div>
                                    </div>

                                    <button id="btn-cancel-quiz-mode" class="quiz-close-btn" title="Hủy tạo Quiz">
                                        <i class="fa-solid fa-xmark"></i>
                                    </button>
                                </div>

                                <label for="quiz-ai-file" class="quiz-upload-area">
                                    <input type="file" id="quiz-ai-file" accept=".pdf" hidden>

                                    <div class="quiz-upload-icon">
                                        <i class="fa-solid fa-file-arrow-up"></i>
                                    </div>

                                    <div class="quiz-upload-content">  
                                        <strong>Nhấn để tải tài liệu lên hoặc kéo thả file vào đây</strong>
                                        <small>Hỗ trợ: .pdf • tối đa 10MB</small>
                                    </div>

                                </label>

                                <div id="quiz-selected-file" class="quiz-selected-file d-none">
                                    <div class="quiz-file-info">
                                        <div class="quiz-file-icon">
                                            <i class="fa-solid fa-file-lines"></i>
                                        </div>
                                        <div>
                                            <div id="quiz-file-name" class="quiz-file-name"></div>
                                            <div class="quiz-file-meta">Sẵn sàng tạo câu hỏi</div>
                                        </div>
                                    </div>

                                    <button type="button" id="quiz-remove-file" class="quiz-remove-file">
                                        <i class="fa-solid fa-trash"></i>
                                    </button>
                                </div>

                                <div class="quiz-difficulty-wrapper">
                                    <div class="quiz-difficulty-section">
                                        <div class="quiz-difficulty-header">
                                            <label>Phân bố độ khó</label>
                                            <span id="quiz-total-count">Tổng: 0 câu</span>
                                        </div>

                                        <div class="quiz-difficulty-grid">
                                            <div class="difficulty-item easy">
                                                <div class="difficulty-label">
                                                    <i class="fa-solid fa-face-smile"></i>
                                                    <span>Dễ</span>
                                                </div>
                                                <input type="number" id="quiz-ai-easy" value="0" min="0" max="20">
                                            </div>

                                            <div class="difficulty-item medium">
                                                <div class="difficulty-label">
                                                    <i class="fa-solid fa-face-meh"></i>
                                                    <span>Trung bình</span>
                                                </div>
                                                <input type="number" id="quiz-ai-medium" value="0" min="0" max="20">
                                            </div>

                                            <div class="difficulty-item hard">
                                                <div class="difficulty-label">
                                                    <i class="fa-solid fa-face-frown"></i>
                                                    <span>Khó</span>
                                                </div>
                                                <input type="number" id="quiz-ai-hard" value="0" min="0" max="20">
                                            </div>

                                        </div>
                                    </div>

                                    <div id="quiz-difficulty-error" class="quiz-floating-error d-none">
                                        <i class="fas fa-exclamation-circle"></i>
                                        <span></span>

                                        <div class="quiz-floating-error-arrow"></div>
                                    </div>
                                </div>
                            </div>

                            <div id="chat-input-controls" class="chat-composer-bar">
                                <div id="chat-actions-container">
                                    <button id="chat-actions-btn" class="btn btn-light btn-icon-circle position-relative" title="Thêm hành động">
                                        <i class="fa-solid fa-plus"></i>
                                        <div id="general-badge" class="notification-badge bg-danger d-none">
                                        </div>
                                    </button>
                                    <div id="chat-actions-menu" class="bg-light rounded d-none">
                                        <button class="chat-action-item btn btn-light border-0" data-action="new_chat">
                                            <i class="icon fa-solid fa-message"></i>
                                            <p>Chat mới</p>
                                        </button>

                                        <button class="chat-action-item btn btn-light border-0 position-relative student-action d-none" data-action="quiz_reminder">
                                            <i class="icon fa-solid fa-list-check text-info"></i>
                                            <p>Nhắc nhở Quiz</p>
                                            <div id="quiz-badge" class="notification-badge bg-danger d-none">
                                            </div>
                                        </button>
                                        <button class="chat-action-item btn btn-light border-0 position-relative student-action d-none" data-action="assignment_reminder">
                                            <i class="icon fa-solid fa-file-circle-check text-info"></i>
                                            <p>Nhắc nhở Assignment</p>
                                            <div id="assignment-badge" class="notification-badge bg-danger d-none">
                                            </div>
                                        </button>

                                        <button class="chat-action-item btn btn-light border-0 teacher-action d-none" data-action="course_progress">
                                            <i class="icon fa-solid fa-chart-line text-info"></i>
                                            <p>Tiến độ khóa học</p>
                                        </button>
                                        <button class="chat-action-item btn btn-light border-0 teacher-action d-none" data-action="create_quiz">
                                            <i class="icon fa-solid fa-wand-magic-sparkles text-warning"></i>
                                            <p>Tạo câu hỏi Quiz</p>
                                        </button>
                                        <button class="chat-action-item btn btn-light border-0 teacher-action d-none" data-action="quiz_doc_settings">
                                            <i class="icon fa-solid fa-sliders text-primary"></i>
                                            <p>Cài đặt gợi ý tài liệu Quiz</p>
                                        </button>

                                    </div>
                                </div>
                                <div class="chat-input-wrapper flex-grow-1">
                                    <textarea id="chat-input" placeholder="Nhập tin nhắn..." rows="1"></textarea>
                                    <div id="input-error" class="input-floating-error d-none">
                                        <i class="fas fa-exclamation-circle"></i>
                                        <span></span>
                                        <div class="input-floating-error-arrow"></div>
                                    </div>
                                </div>
                                <button id="send-btn" class="btn btn-primary btn-icon-circle" title="Gửi tin nhắn">
                                    <i class="fa-solid fa-paper-plane"></i>
                                </button>
                            </div>
                        </div>
                    </div>

                </div>';
        $PAGE->requires->js_call_amd('local_mychatbot/chatbot', 'init', []);
        $PAGE->requires->js_call_amd('local_mychatbot/chatbot', 'injectIcon', []);
        $PAGE->requires->js_call_amd('local_mychatbot/chatbot', 'checkCapability', []);
    }
}

