define(['jquery', 'core/ajax', 'core/notification'], function($, ajax, notification) {
    var chatbotContainer = null;
    var chatWindow = null;
    var chatInput = null;
    var sendButton = null;
    var closeButton = null;
    var expandButton = null;
    var themeToggleBtn = null;
    var chatbotIcon = null;
    var chatActionsButton = null;
    var chatActionsMenu = null;
    var sidebar = null;
    var sidebarEmpty = null;
    var sidebarContent = null;
    var sidebarToggleBtn = null;
    var isCheckingStatus = false;
    var currentConversationId = 0;
    var NoConversation = true;
    // BIẾN NÀY ĐỂ QUẢN LÝ TRẠNG THÁI INPUT
    var inputMode = 'chat'; // Giá trị có thể là 'chat' hoặc 'quiz'
    var selectedQuizFile = null;
    var MAX_QUIZ_FILE_BYTES = 10 * 1024 * 1024; // 10MB
    // QUẢN LÝ CHUYỂN CẢNH CUỘC HỘI THOẠI (chống giật & chống race condition)
    var conversationSwitchToken = 0;
    var conversationSwitchTimers = [];
    // QUẢN LÝ PHIÊN QUIZ STUDY HUB (hủy callback AJAX trễ khi user chuyển màn hình)
    var quizHubSessionToken = 0;
    var CONVERSATION_EXIT_MS = 150;
    var CONVERSATION_ENTER_MS = 280;
    var CONVERSATION_STAGGER_MS = 28;
    var CONVERSATION_MAX_STAGGER_ITEMS = 8;
    // QUẢN LÝ KÉO THẢ CO DÃN KÍCH THƯỚC KHUNG CHATBOT (60fps Pointer Events + localStorage)
    var PANEL_SIZE_STORAGE_KEY = 'local_mychatbot_panel_size_v1';
    var MIN_MAIN_WIDTH = 340;
    var MIN_PANEL_HEIGHT = 400;
    var VIEWPORT_SAFE_MARGIN = 32;
    var customPanelSize = null;
    var isPanelExpanded = false;
    var preExpandPanelSize = null;
    // QUẢN LÝ CHẾ ĐỘ GIAO DIỆN SÁNG / TỐI (localStorage, cách ly trong #chatbot-container)
    var THEME_STORAGE_KEY = 'local_mychatbot_theme_v1';
    var currentTheme = 'light';
    var themeSwitchTimer = null;

    // Múi giờ chuẩn IANA thống nhất toàn hệ thống (Moodle, MariaDB, FastAPI, Frontend)
    var APP_TIMEZONE = 'Asia/Ho_Chi_Minh';
    var VN_OFFSET_MS = 7 * 60 * 60 * 1000;

    /**
     * Tách Unix timestamp (giây) thành các thành phần ngày/giờ cố định theo múi giờ Asia/Ho_Chi_Minh.
     * Đảm bảo hiển thị đồng nhất trên mọi trình duyệt bất kể múi giờ hệ điều hành.
     * @param {number} timestampInSeconds
     * @returns {{year: string, month: string, day: string, hour: string, minute: string, weekday: string}}
     */
    function getVnDateParts(timestampInSeconds) {
        const tsSec = Number(timestampInSeconds) || getCurrentTime();
        const date = new Date(tsSec * 1000);
        const weekdayMap = {
            Sun: 'CN',
            Mon: 'T2',
            Tue: 'T3',
            Wed: 'T4',
            Thu: 'T5',
            Fri: 'T6',
            Sat: 'T7'
        };
        try {
            const formatter = new Intl.DateTimeFormat('en-GB', {
                timeZone: APP_TIMEZONE,
                weekday: 'short',
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
                hour: '2-digit',
                minute: '2-digit',
                hourCycle: 'h23'
            });
            const parts = {};
            formatter.formatToParts(date).forEach(function(part) {
                parts[part.type] = part.value;
            });
            const rawHour = parts.hour === '24' ? '00' : (parts.hour || '00');
            return {
                year: parts.year || '',
                month: parts.month || '01',
                day: parts.day || '01',
                hour: rawHour.padStart(2, '0'),
                minute: (parts.minute || '00').padStart(2, '0'),
                weekday: weekdayMap[parts.weekday] || 'T2'
            };
        } catch (e) {
            const shifted = new Date(tsSec * 1000 + VN_OFFSET_MS);
            const weekdays = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
            return {
                year: String(shifted.getUTCFullYear()),
                month: String(shifted.getUTCMonth() + 1).padStart(2, '0'),
                day: String(shifted.getUTCDate()).padStart(2, '0'),
                hour: String(shifted.getUTCHours()).padStart(2, '0'),
                minute: String(shifted.getUTCMinutes()).padStart(2, '0'),
                weekday: weekdays[shifted.getUTCDay()]
            };
        }
    }

    /**
     * Định dạng một Unix timestamp (tính bằng giây)
     * thành chuỗi ngày giờ theo múi giờ Asia/Ho_Chi_Minh (ví dụ: "Wed, Dec 4, 8:06 PM")
     * @param {number} timestampInSeconds - Timestamp từ PHP (tính bằng giây)
     */
    function formatTimestamp(timestampInSeconds) {
        const now = new Date(timestampInSeconds * 1000);
        const dateOptions = {
            timeZone: APP_TIMEZONE,
            weekday: 'short',
            month: 'short',
            day: 'numeric'
        };
        const timeOptions = {
            timeZone: APP_TIMEZONE,
            hour: 'numeric',
            minute: '2-digit',
            hour12: true
        };
        const dateString = now.toLocaleDateString('en-US', dateOptions);
        const timeString = now.toLocaleTimeString('en-US', timeOptions);
        return `${dateString}, ${timeString}`;
    }
    /**
     * Trả về timestamp Unix HIỆN TẠI (tính bằng giây)
     * @returns {number}
     */
    function getCurrentTime() {
        return Math.floor(Date.now() / 1000);
    }
    /**
     * Show welcome message in chat window
     * @param {string} userFullName - User's full name
     */
    function showWelcomeMessage(userFullName) {
        let welcomeMsg = $('<p>')
            .addClass('welcome-message')
            .text(`Xin chào ${userFullName}!`);

        if (!prefersReducedMotion()) {
            welcomeMsg.addClass('msg-live-enter');
            welcomeMsg.one('animationend', function() {
                welcomeMsg.removeClass('msg-live-enter');
            });
        }
        chatWindow.append(welcomeMsg);
    }
    /**
     * Delete welcome message in chat window
     */
    function deleteWelcomeMessage() {
        $('.welcome-message').remove();
    }
    /**
     * Kiểm tra người dùng có bật chế độ giảm chuyển động trên hệ điều hành không
     * @returns {boolean}
     */
    function prefersReducedMotion() {
        return Boolean(
            window.matchMedia &&
            window.matchMedia('(prefers-reduced-motion: reduce)').matches
        );
    }

    /**
     * Đăng ký timer thuộc luồng chuyển cuộc hội thoại để có thể hủy sạch khi chuyển nhanh
     * @param {number} timerId
     * @returns {number}
     */
    function registerSwitchTimer(timerId) {
        conversationSwitchTimers.push(timerId);
        return timerId;
    }

    /**
     * Hủy toàn bộ timer chuyển cảnh đang chờ và vô hiệu hóa callback Quiz Study Hub cũ
     */
    function clearSwitchTimers() {
        quizHubSessionToken++;
        conversationSwitchTimers.forEach(function(id) {
            clearTimeout(id);
        });
        conversationSwitchTimers = [];
    }

    /**
     * Hủy mọi tác vụ chuyển đổi hội thoại đang chạy (khi user đổi sang hành động khác)
     */
    function cancelPendingConversationSwitch() {
        conversationSwitchToken++;
        clearSwitchTimers();
        if (chatWindow && chatWindow.length) {
            chatWindow.stop(true, false).removeClass('is-switching-out');
        }
        if (sidebarContent && sidebarContent.length) {
            sidebarContent.find('.sidebar-item.is-loading').removeClass('is-loading');
        }
    }

    /**
     * Tạo khung shimmer skeleton hiển thị mượt khi lịch sử hội thoại tải chậm hơn 150ms
     * @returns {jQuery}
     */
    function createConversationSkeleton() {
        return $(`
            <div class="chat-skeleton-loader" aria-busy="true" aria-label="Đang tải nội dung cuộc trò chuyện">
                <div class="chat-skeleton-row is-user">
                    <div class="chat-skeleton-bubble skel-short"></div>
                </div>
                <div class="chat-skeleton-row is-bot">
                    <div class="chat-skeleton-avatar"></div>
                    <div class="chat-skeleton-bubble skel-tall"></div>
                </div>
                <div class="chat-skeleton-row is-user">
                    <div class="chat-skeleton-bubble skel-medium"></div>
                </div>
            </div>
        `);
    }

    /**
     * Chạy hiệu ứng fade-out nhẹ cho các tin nhắn hiện tại trong #chat-window
     * @param {number} token - Switch token hiện tại
     * @param {number} durationMs - Thời lượng fade-out (ms)
     * @returns {Promise<void>}
     */
    function fadeOutChatWindow(token, durationMs = CONVERSATION_EXIT_MS) {
        if (
            !chatWindow ||
            !chatWindow.length ||
            chatWindow.children().length === 0 ||
            prefersReducedMotion() ||
            durationMs <= 0
        ) {
            return Promise.resolve();
        }
        chatWindow.stop(true, false).addClass('is-switching-out');
        // Force layout để đảm bảo transition chạy từ trạng thái hiện tại
        void chatWindow[0].offsetHeight;

        return new Promise(function(resolve) {
            registerSwitchTimer(setTimeout(function() {
                resolve();
            }, durationMs));
        });
    }

    /**
     * Tính độ trễ stagger chỉ cho N tin nhắn cuối (vùng nhìn thấy ở đáy khung chat)
     * @param {number} index - Vị trí tin nhắn trong mảng
     * @param {number} totalCount - Tổng số tin nhắn
     * @returns {number} Độ trễ (ms)
     */
    function computeTailStaggerDelay(index, totalCount) {
        if (prefersReducedMotion() || totalCount <= 1) {
            return 0;
        }
        var staggerStart = Math.max(0, totalCount - CONVERSATION_MAX_STAGGER_ITEMS);
        if (index < staggerStart) {
            return 0;
        }
        return (index - staggerStart) * CONVERSATION_STAGGER_MS;
    }

    /**
     * Căn sẵn vị trí cuộn đáy khi các tin nhắn còn ẩn (.msg-enter-prepare) rồi kích hoạt trượt hiện mượt mà
     * @param {Array<jQuery>} wrappers - Danh sách phần tử tin nhắn đã mount vào DOM
     * @param {number} token - Switch token hiện tại
     * @param {boolean} scrollToBottom - Có đặt sẵn vị trí cuộn ở đáy hay không
     */
    function revealPreparedMessages(wrappers, token, scrollToBottom = true) {
        if (!chatWindow || !chatWindow.length || token !== conversationSwitchToken) {
            return;
        }
        var validWrappers = (wrappers || []).filter(function(w) {
            return w && w.length;
        });

        // Đặt vị trí cuộn đáy NGAY TRƯỚC KHI hiện hình để loại bỏ hoàn toàn cảm giác cuộn giật 400ms
        if (scrollToBottom) {
            chatWindow[0].scrollTop = chatWindow[0].scrollHeight;
        }

        if (validWrappers.length === 0) {
            return;
        }

        if (prefersReducedMotion()) {
            validWrappers.forEach(function(w) {
                w.removeClass('msg-enter-prepare msg-enter-active');
            });
            return;
        }

        var maxDelay = 0;
        validWrappers.forEach(function(w, idx) {
            var delay = computeTailStaggerDelay(idx, validWrappers.length);
            if (delay > maxDelay) {
                maxDelay = delay;
            }
            if (w[0]) {
                w[0].style.setProperty('--cb-enter-delay', delay + 'ms');
            }
        });

        // Đảm bảo trình duyệt commit frame opacity: 0 ở vị trí scroll đáy trước khi bắt đầu trượt hiện
        void chatWindow[0].offsetHeight;

        window.requestAnimationFrame(function() {
            if (token !== conversationSwitchToken) {
                return;
            }
            if (scrollToBottom) {
                chatWindow[0].scrollTop = chatWindow[0].scrollHeight;
            }
            validWrappers.forEach(function(w) {
                w.addClass('msg-enter-active');
            });

            // Gỡ các class animation sau khi kết thúc để giải phóng GPU layer
            registerSwitchTimer(setTimeout(function() {
                if (token !== conversationSwitchToken) {
                    return;
                }
                validWrappers.forEach(function(w) {
                    w.removeClass('msg-enter-prepare msg-enter-active');
                    if (w[0]) {
                        w[0].style.removeProperty('--cb-enter-delay');
                    }
                });
            }, CONVERSATION_ENTER_MS + maxDelay + 60));
        });
    }

    /**
     * Đo tràn chiều cao bong bóng tin nhắn và gắn nút mở rộng nếu cần
     * @param {jQuery} messageElement
     * @param {boolean} sync - true để đo đồng bộ trước khi reveal (tránh giật layout)
     */
    function setupMessageOverflow(messageElement, sync = false) {
        var contentBubble = null;
        if (messageElement.hasClass('user-message-wrapper')) {
            contentBubble = messageElement.find('.user-message');
        } else if (messageElement.hasClass('bot-message-wrapper')) {
            contentBubble = messageElement.find('.bot-message');
        }
        if (!contentBubble || !contentBubble.length) {
            return;
        }

        var isRichInteractiveCard = contentBubble.hasClass('quiz-preview-bot-message')
            || contentBubble.hasClass('analytics-bot-message')
            || contentBubble.find('.quiz-preview-container, .analytics-kpi-grid, .chart-message').length > 0;
        if (isRichInteractiveCard) {
            contentBubble.addClass('is-rich-card');
            return;
        }

        // Bong bóng RAG có tài liệu tham khảo: chỉ thu gọn phần nội dung chữ để chip PDF/Web luôn hiển thị rõ
        if (contentBubble.hasClass('has-rag-refs')) {
            var ragBodyEl = contentBubble.find('.bot-message-body')[0];
            var ragHeadEl = contentBubble.find('.rag-msg-head');
            var measureRagBody = function() {
                if (!ragBodyEl || !document.body.contains(ragBodyEl) || ragHeadEl.find('.qrh-doc-toggle-btn').length > 0) {
                    return;
                }
                if (ragBodyEl.scrollHeight > 220) {
                    var startCollapsed = Boolean(contentBubble.data('ragCollapseDefault'));
                    if (startCollapsed) {
                        contentBubble.addClass('is-body-collapsed');
                    }
                    var toggleBtn = $(`
                        <button type="button" class="qrh-doc-toggle-btn" aria-expanded="${startCollapsed ? 'false' : 'true'}">
                            <span>${startCollapsed ? 'Xem chi tiết' : 'Thu gọn'}</span>
                            <i class="fa-solid ${startCollapsed ? 'fa-chevron-down' : 'fa-chevron-up'}"></i>
                        </button>
                    `);
                    toggleBtn.on('click', function(e) {
                        e.stopPropagation();
                        var collapsedNow = contentBubble.toggleClass('is-body-collapsed').hasClass('is-body-collapsed');
                        $(this)
                            .attr('aria-expanded', collapsedNow ? 'false' : 'true')
                            .html(collapsedNow
                                ? '<span>Xem chi tiết</span> <i class="fa-solid fa-chevron-down"></i>'
                                : '<span>Thu gọn</span> <i class="fa-solid fa-chevron-up"></i>');
                    });
                    ragHeadEl.append(toggleBtn);
                }
            };
            if (sync) {
                measureRagBody();
            } else {
                setTimeout(measureRagBody, 10);
            }
            return;
        }

        var contentEl = contentBubble[0];
        var measureAndAttach = function() {
            if (!contentEl || !document.body.contains(contentEl) || contentBubble.hasClass('is-overflowing')) {
                return;
            }
            var isOverflowing = contentEl.scrollHeight > contentEl.clientHeight;
            if (isOverflowing) {
                // Thêm class này để kích hoạt gradient CSS
                contentBubble.addClass('is-overflowing');

                // Nếu bị tràn, tạo và thêm nút "Mở rộng"
                var expandBtn = $('<button class="message-expand-btn" title="Hiển thị thêm"></button>');

                expandBtn.on('click', function(e) {
                    e.stopPropagation();
                    var button = $(this);
                    var isCurrentlyExpanded = contentBubble.hasClass('expanded');
                    var beforeMessage = contentBubble.outerHeight(true);
                    contentBubble.toggleClass('expanded');
                    var afterMessage = contentBubble.outerHeight(true);
                    if (isCurrentlyExpanded) {
                        button.attr('title', 'Hiển thị thêm');
                        chatWindow.scrollTop(chatWindow.scrollTop() - (beforeMessage - afterMessage));
                    } else {
                        button.attr('title', 'Thu gọn');
                        chatWindow.scrollTop(chatWindow.scrollTop() - (beforeMessage - afterMessage));
                    }
                });

                contentBubble.prepend(expandBtn);
            }
        };

        if (sync) {
            measureAndAttach();
        } else {
            setTimeout(measureAndAttach, 10);
        }
    }

    /**
     * Add message to chat window and auto-scroll
     * @param {jQuery} messageElement - jQuery element to append
     * @param {boolean} autoScroll - whether to auto-scroll to bottom, default true
     * @param {Object} options - Tùy chọn hiệu ứng ({ batchMode, liveEnter })
     * @returns {jQuery}
     */
    function appendMessage(messageElement, autoScroll = true, options = {}) {
        var opts = options || {};
        if (chatWindow && chatWindow.length) {
            var isBatch = Boolean(opts.batchMode);
            if (isBatch) {
                messageElement.addClass('msg-enter-prepare');
            } else if (opts.liveEnter && !prefersReducedMotion()) {
                messageElement.addClass('msg-live-enter');
                messageElement.one('animationend', function() {
                    messageElement.removeClass('msg-live-enter');
                });
                setTimeout(function() {
                    messageElement.removeClass('msg-live-enter');
                }, 260);
            }

            // 1. Nối element vào cửa sổ chat
            chatWindow.append(messageElement);

            // 2. Đo overflow (đồng bộ khi batch history để không giật chiều cao sau khi hiện)
            setupMessageOverflow(messageElement, isBatch);

            // 3. Cuộn xuống dưới cùng nếu autoScroll = true và không ở chế độ batch
            if (autoScroll && !isBatch) {
                chatWindow.scrollTop(chatWindow.prop("scrollHeight"));
            }
        }
        return messageElement;
    }
    /**
     * Show system message in chat window
     * @param {string} text - Message text
     * @param {string} type - 'status-ok' or 'status-error' or 'info'
     * @param {Object} options - Tùy chọn hiệu ứng ({ batchMode, liveEnter })
     * @returns {jQuery}
     */
    function showSystemMessage(text, type, options = {}) {
        const msg = $('<div>')
            .addClass('system-message m-1 p-2')
            .addClass(type);
        const prg = $('<p>').text(text);
        msg.append(prg);
        return appendMessage(msg, false, options);
    }
    /**
     * Delete system messages in chat window
     */
    function deleteSystemMessages() {
        $('.system-message').remove();
    }
    /**
     * Hiển thị tin nhắn của người dùng
     * @param {string} text - Nội dung tin nhắn
     * @param {number} timestamp - (Tùy chọn) Timestamp (giây) để hiển thị
     * @param {boolean} autoScroll - whether to auto-scroll to bottom, default true
     * @param {Object} options - Tùy chọn hiệu ứng ({ batchMode, liveEnter })
     * @returns {jQuery}
     */
    function showUserMessage(text, timestamp = null, autoScroll = true, options = {}) {
        const opts = options || {};
        const userMessageWrapper = $('<div>').addClass('user-message-wrapper');
        const userAvatarIcon = $('<i>').addClass('fa-solid fa-user ml-2');
        const userMessageContent = $('<div>').addClass('user-message');
        const formattedText = text
            .replace(/\n/g, '<br>')
            .replace(/(<br>\s*)+/g, '<br>');
        const userParagraph = $('<p>').html(formattedText);
        // Thêm nội dung chính
        userMessageContent.append(userParagraph);
        // Dùng timestamp được cung cấp, hoặc lấy time hiện tại nếu là null
        const formattedTime = formatTimestamp(timestamp || getCurrentTime());
        const userTimestamp = $('<div>').addClass('timestamp').text(formattedTime);
        userMessageContent.append(userTimestamp);
        userMessageWrapper.append(userMessageContent).append(userAvatarIcon);
        return appendMessage(userMessageWrapper, autoScroll, {
            batchMode: Boolean(opts.batchMode),
            liveEnter: !opts.batchMode && opts.liveEnter !== false
        });
    }
    /**
     * Hiển thị tin nhắn của bot
     * @param {string} text - Nội dung tin nhắn
     * @param {Array} fileinfos - (Tùy chọn) Danh sách file đính kèm
     * @param {Array} webinfos - (Tùy chọn) Danh sách kết quả web search
     * @param {number} timestamp - (Tùy chọn) Timestamp (giây) để hiển thị
     * @param {boolean} autoScroll - whether to auto-scroll to bottom, default true
     * @param {Object} options - Tùy chọn hiệu ứng ({ batchMode, liveEnter })
     * @returns {jQuery}
     */
    function showBotMessage(text, fileinfos = null, webinfos = null, timestamp = null, autoScroll = true, options = {}) {
        const opts = options || {};
        const botMessageWrapper = $('<div>').addClass('bot-message-wrapper');
        const botAvatarIcon = $('<i>').addClass('fa-solid fa-robot mr-2');
        const botMessageContent = $('<div>').addClass('bot-message');
        const botBody = $('<div>').addClass('bot-message-body').html(text || '');

        const pdfSection = buildPdfChips(fileinfos);
        const webSection = buildWebChips(webinfos);
        const hasRagRefs = Boolean(pdfSection || webSection);

        if (hasRagRefs) {
            botMessageContent.addClass('has-rag-refs');
            botMessageContent.data('ragCollapseDefault', Boolean(opts.batchMode));

            let badgeClass = 'is-pdf';
            let badgeHtml = '<i class="fa-solid fa-book-open"></i> Tài liệu khóa học';
            if (pdfSection && webSection) {
                badgeClass = 'is-mixed';
                badgeHtml = '<i class="fa-solid fa-layer-group"></i> Tài liệu &amp; Web';
            } else if (!pdfSection && webSection) {
                botMessageContent.addClass('is-web-only');
                badgeClass = 'is-web';
                badgeHtml = '<i class="fa-solid fa-globe"></i> Tìm kiếm Web';
            }

            const head = $('<div>').addClass('rag-msg-head');
            head.append($('<span>').addClass(`rag-source-badge ${badgeClass}`).html(badgeHtml));
            botMessageContent.append(head);
        }

        // Thêm nội dung chính
        botMessageContent.append(botBody);

        // Thêm khối tài liệu tham khảo dạng Resource Chips đồng bộ Quiz Study Hub
        if (hasRagRefs) {
            const refsWrap = $('<div>').addClass('rag-refs-wrap');
            if (pdfSection) {
                refsWrap.append(pdfSection);
            }
            if (webSection) {
                refsWrap.append(webSection);
            }
            botMessageContent.append(refsWrap);
        }

        // Dùng timestamp được cung cấp, hoặc lấy time hiện tại nếu là null
        const formattedTime = formatTimestamp(timestamp || getCurrentTime());
        const botTimestamp = $('<div>').addClass('timestamp').text(formattedTime);

        botMessageContent.append(botTimestamp);
        botMessageWrapper.append(botAvatarIcon).append(botMessageContent);
        return appendMessage(botMessageWrapper, autoScroll, {
            batchMode: Boolean(opts.batchMode),
            liveEnter: !opts.batchMode && opts.liveEnter !== false
        });
    }
    /**
     * Tải tất cả tiêu đề cuộc trò chuyện
     */
    function loadConversationTitles() {
        ajax.call([{
            methodname: 'local_mychatbot_get_conversation_titles',
            args: {},
            done: function(titles) {
                // Xóa danh sách tiêu đề cũ
                sidebarContent.empty();
                if (titles.length === 0) {
                    NoConversation = true;
                }
                else {
                    NoConversation = false;
                    // Thêm từng tiêu đề vào sidebar
                    titles.forEach(function(conv) {
                        addConversationTitleToSidebar(conv.id, conv.title, false);
                    });
                }
            },
            fail: function(ex) {
                notification.exception(ex);
                showSystemMessage(`Lỗi tải danh sách tiêu đề hội thoại: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Thêm một tiêu đề vào sidebar
     * @param {number} id - ID của cuộc trò chuyện
     * @param {string} title - Tiêu đề
     * @param {boolean} prepend - Thêm vào đầu (true) hay cuối (false)
     */
    function addConversationTitleToSidebar(id, title, prepend = false) {
        const item = $('<button>')
            .addClass('btn btn-light sidebar-item')
            .attr('data-id', id)
            .text(title);

        item.on('click', function() {
            onConversationClick(id, $(this));
        });

        if (prepend) {
            sidebarContent.prepend(item);
        } else {
            sidebarContent.append(item);
        }
    }

    /**
     * Xử lý khi click vào một tiêu đề cuộc hội thoại trên sidebar (chuyển cảnh mượt, không giật)
     * @param {number} id - ID của cuộc trò chuyện
     * @param {any} element - Nút đã được click
     */
    function onConversationClick(id, element) {
        // Nếu đang đứng đúng cuộc hội thoại này (đã tải thành công và không lỗi) thì tránh xóa & tải lại gây nháy
        var isSameConversation = (
            Number(id) === Number(currentConversationId) &&
            element && element.hasClass('active') &&
            chatWindow && chatWindow.length &&
            chatWindow.children().length > 0 &&
            !chatWindow.hasClass('is-switching-out') &&
            chatWindow.find('.chat-skeleton-loader, .system-message.status-error').length === 0
        );
        if (isSameConversation) {
            if (window.innerWidth < 768 && chatbotContainer && chatbotContainer.hasClass('sidebar-expanded')) {
                chatbotContainer.removeClass('sidebar-expanded');
                $('#sidebar-backdrop').addClass('d-none');
            }
            return;
        }

        var wasAlreadySwitchingOut = Boolean(chatWindow && chatWindow.hasClass('is-switching-out'));
        clearSwitchTimers();
        var switchToken = ++conversationSwitchToken;

        // Đặt lại ID hiện tại
        currentConversationId = id;

        // Đánh dấu "active" ngay lập tức để phản hồi tức thì
        sidebarContent.find('.sidebar-item').removeClass('active is-loading');
        element.addClass('active');

        // Trên mobile, đóng sidebar drawer sau khi chọn cuộc trò chuyện
        if (window.innerWidth < 768 && chatbotContainer && chatbotContainer.hasClass('sidebar-expanded')) {
            chatbotContainer.removeClass('sidebar-expanded');
            $('#sidebar-backdrop').addClass('d-none');
        }

        // Giữ viền container ổn định khi chuyển đổi lịch sử (không nháy viền neon xoay)
        chatbotContainer.addClass('no-before no-after');

        var requestCompleted = false;
        var exitCompleted = false;
        var fetchedMessages = null;
        var fetchError = null;

        var renderLoadedConversation = function() {
            if (switchToken !== conversationSwitchToken) {
                return;
            }
            element.removeClass('is-loading');
            chatWindow.stop(true, false).removeClass('is-switching-out').empty();

            if (fetchError) {
                notification.exception(fetchError);
                var errEl = showSystemMessage(
                    `Lỗi tải lịch sử hội thoại: (${fetchError.message})`,
                    'status-error',
                    { batchMode: true }
                );
                revealPreparedMessages([errEl], switchToken, false);
                return;
            }

            if (!fetchedMessages || fetchedMessages.length === 0) {
                var emptyEl = showSystemMessage('Đoạn chat chưa có nội dung.', 'info', { batchMode: true });
                revealPreparedMessages([emptyEl], switchToken, false);
                return;
            }

            // Render batch các tin nhắn ở trạng thái ẩn rồi trượt lên ngay tại đáy (không cuộn giật)
            var wrappers = [];
            fetchedMessages.forEach(function(msg) {
                wrappers.push(showUserMessage(msg.usermessage, msg.timecreated, false, { batchMode: true }));
                wrappers.push(showBotMessage(
                    msg.botresponse,
                    msg.fileinfos,
                    msg.websearchinfos,
                    msg.timecreated,
                    false,
                    { batchMode: true }
                ));
            });
            revealPreparedMessages(wrappers, switchToken, true);
        };

        // 1. Chạy song song hiệu ứng fade-out tin nhắn cũ (150ms)
        fadeOutChatWindow(switchToken, wasAlreadySwitchingOut ? 60 : CONVERSATION_EXIT_MS).then(function() {
            if (switchToken !== conversationSwitchToken) {
                return;
            }
            exitCompleted = true;
            if (requestCompleted) {
                renderLoadedConversation();
            } else {
                // Chỉ hiện shimmer skeleton nếu API chậm hơn thời gian fade-out
                element.addClass('is-loading');
                chatWindow.removeClass('is-switching-out').empty().append(createConversationSkeleton());
            }
        });

        // 2. Chạy song song gọi API lấy lịch sử chat
        ajax.call([{
            methodname: 'local_mychatbot_get_conversation_history',
            args: { conversationid: id },
            done: function(messages) {
                if (switchToken !== conversationSwitchToken) {
                    return;
                }
                requestCompleted = true;
                fetchedMessages = messages;
                if (exitCompleted) {
                    renderLoadedConversation();
                }
            },
            fail: function(ex) {
                if (switchToken !== conversationSwitchToken) {
                    return;
                }
                requestCompleted = true;
                fetchError = ex;
                if (exitCompleted) {
                    renderLoadedConversation();
                }
            }
        }]);
    }
    /**
     * Toggle chat actions menu
     */
    function toggleChatActionsMenu() {
        if (chatActionsMenu && chatActionsMenu.length) {
            chatActionsMenu.toggleClass('d-none');
        }
    }
    /**
     * Kiểm tra phiên Quiz Study Hub hiện tại còn đang hiển thị trong chatWindow hay không
     * @param {jQuery} hub
     * @param {number} token
     * @returns {boolean}
     */
    function isQuizHubActive(hub, token) {
        return Boolean(
            token === quizHubSessionToken &&
            hub &&
            hub.length &&
            chatWindow &&
            chatWindow.length &&
            hub.closest('#chat-window').length > 0
        );
    }

    /**
     * Định dạng thời gian ngắn gọn kiểu Việt Nam theo múi giờ Asia/Ho_Chi_Minh (VD: "14:35 03/12")
     * @param {number} timestampInSeconds
     * @returns {string}
     */
    function formatShortVnDateTime(timestampInSeconds) {
        const p = getVnDateParts(timestampInSeconds);
        return `${p.hour}:${p.minute} ${p.day}/${p.month}`;
    }

    /**
     * Tách Unix timestamp (giây) thành các phần của Mini Calendar Date Tile theo múi giờ Asia/Ho_Chi_Minh
     * @param {number} timestampInSeconds
     * @returns {{weekday: string, dateStr: string, timeStr: string}}
     */
    function formatCalendarTileParts(timestampInSeconds) {
        const p = getVnDateParts(timestampInSeconds);
        return {
            weekday: p.weekday,
            dateStr: `${p.day}/${p.month}`,
            timeStr: `${p.hour}:${p.minute}`
        };
    }

    /**
     * Phân tích chuỗi ngày giờ định dạng Việt Nam "HH:MM dd/mm/yyyy" (UTC+7) thành đối tượng Date tuyệt đối
     * @param {string} dateStr
     * @returns {Date|null}
     */
    function parseVnDateTime(dateStr) {
        const match = String(dateStr || '').trim().match(/^(\d{1,2}):(\d{2})\s+(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
        if (!match) {
            return null;
        }
        const utcMs = Date.UTC(
            parseInt(match[5], 10),
            parseInt(match[4], 10) - 1,
            parseInt(match[3], 10),
            parseInt(match[1], 10),
            parseInt(match[2], 10),
            0,
            0
        ) - VN_OFFSET_MS;
        const target = new Date(utcMs);
        return isNaN(target.getTime()) ? null : target;
    }

    /**
     * Tính nhãn đếm ngược tương đối từ chuỗi hạn đóng "HH:MM dd/mm/yyyy"
     * @param {string} deadlineStr
     * @returns {string}
     */
    function formatRelativeDeadline(deadlineStr) {
        const target = parseVnDateTime(deadlineStr);
        if (!target) {
            return '';
        }
        const diffMs = target.getTime() - Date.now();
        if (isNaN(diffMs)) {
            return '';
        }
        const diffMin = Math.floor(diffMs / 60000);
        if (diffMin <= 0) {
            return 'Sắp đóng';
        }
        if (diffMin < 60) {
            return `Còn ${diffMin} phút`;
        }
        const diffHours = Math.floor(diffMin / 60);
        const remMin = diffMin % 60;
        if (diffHours < 24) {
            return remMin > 0 ? `Còn ${diffHours}g ${remMin}p` : `Còn ${diffHours} giờ`;
        }
        const diffDays = Math.floor(diffHours / 24);
        const remHours = diffHours % 24;
        if (diffDays < 7 && remHours > 0) {
            return `Còn ${diffDays} ngày ${remHours}g`;
        }
        return `Còn ${diffDays} ngày`;
    }

    /**
     * Tính nhãn thời gian tương đối cho mốc sắp mở nộp bài tập "HH:MM dd/mm/yyyy"
     * @param {string} openDateStr
     * @returns {string}
     */
    function formatRelativeOpenDate(openDateStr) {
        const target = parseVnDateTime(openDateStr);
        if (!target) {
            return '';
        }
        const diffMs = target.getTime() - Date.now();
        if (isNaN(diffMs)) {
            return '';
        }
        const diffMin = Math.floor(diffMs / 60000);
        if (diffMin <= 0) {
            return 'Đã đến giờ mở';
        }
        if (diffMin < 60) {
            return `Mở sau ${diffMin} phút`;
        }
        const diffHours = Math.floor(diffMin / 60);
        const remMin = diffMin % 60;
        if (diffHours < 24) {
            return remMin > 0 ? `Mở sau ${diffHours}g ${remMin}p` : `Mở sau ${diffHours} giờ`;
        }
        const diffDays = Math.floor(diffHours / 24);
        const remHours = diffHours % 24;
        if (diffDays < 7 && remHours > 0) {
            return `Mở sau ${diffDays} ngày ${remHours}g`;
        }
        return `Mở sau ${diffDays} ngày`;
    }

    /**
     * Phân tích chuỗi formatted_quizzes[].content thành thông tin có cấu trúc để hiển thị card
     * @param {string} rawContent
     * @returns {{quizName: string, courseName: string, deadlineText: string, relativeText: string}}
     */
    function parseQuizReminderContent(rawContent) {
        const cleaned = String(rawContent || '').trim();
        const pattern = /^[-•*]?\s*(.+?)\s+(?:của|thuộc)\s+khóa\s+(.+?)\s+sẽ\s+(?:kết thúc vào|đóng lúc)\s+(\d{1,2}:\d{2}\s+\d{1,2}\/\d{1,2}\/\d{4})\.?\s*$/i;
        const match = cleaned.match(pattern);
        if (match) {
            const deadlineText = match[3].trim();
            return {
                quizName: match[1].trim(),
                courseName: match[2].trim(),
                deadlineText: deadlineText,
                relativeText: formatRelativeDeadline(deadlineText)
            };
        }
        return {
            quizName: cleaned.replace(/^[-•*]\s*/, ''),
            courseName: '',
            deadlineText: '',
            relativeText: ''
        };
    }

    /**
     * Phân tích chuỗi nhắc nhở Assignment thành thông tin có cấu trúc (hỗ trợ cả đã mở nộp & sắp mở nộp)
     * @param {string} rawContent
     * @returns {{assignmentName: string, courseName: string, openDateText: string, openRelativeText: string, deadlineText: string, relativeText: string}}
     */
    function parseAssignmentReminderContent(rawContent) {
        const cleaned = String(rawContent || '').trim();
        const upcomingPattern = /^[-•*]?\s*(.+?)\s+(?:của|thuộc)\s+khóa\s+(.+?)\s+sẽ\s+mở\s+nộp\s+vào\s+(\d{1,2}:\d{2}\s+\d{1,2}\/\d{1,2}\/\d{4})\s+và\s+(?:kết thúc vào|đóng lúc)\s+(\d{1,2}:\d{2}\s+\d{1,2}\/\d{1,2}\/\d{4})\.?\s*$/i;
        const upcomingMatch = cleaned.match(upcomingPattern);
        if (upcomingMatch) {
            const openDateText = upcomingMatch[3].trim();
            const deadlineText = upcomingMatch[4].trim();
            return {
                assignmentName: upcomingMatch[1].trim(),
                courseName: upcomingMatch[2].trim(),
                openDateText: openDateText,
                openRelativeText: formatRelativeOpenDate(openDateText),
                deadlineText: deadlineText,
                relativeText: formatRelativeDeadline(deadlineText)
            };
        }

        const openPattern = /^[-•*]?\s*(.+?)\s+(?:của|thuộc)\s+khóa\s+(.+?)\s+sẽ\s+(?:kết thúc vào|đóng lúc)\s+(\d{1,2}:\d{2}\s+\d{1,2}\/\d{1,2}\/\d{4})\.?\s*$/i;
        const openMatch = cleaned.match(openPattern);
        if (openMatch) {
            const deadlineText = openMatch[3].trim();
            return {
                assignmentName: openMatch[1].trim(),
                courseName: openMatch[2].trim(),
                openDateText: '',
                openRelativeText: '',
                deadlineText: deadlineText,
                relativeText: formatRelativeDeadline(deadlineText)
            };
        }

        return {
            assignmentName: cleaned.replace(/^[-•*]\s*/, ''),
            courseName: '',
            openDateText: '',
            openRelativeText: '',
            deadlineText: '',
            relativeText: ''
        };
    }

    /**
     * Tạo skeleton shimmer gọn cho từng khu vực đang tải trong Quiz Study Hub
     * @param {number} count
     * @returns {string}
     */
    function createHubSkeleton(count = 2) {
        let html = '';
        for (let i = 0; i < count; i++) {
            html += `
                <div class="qrh-skeleton-card" aria-busy="true">
                    <div class="qrh-skeleton-line w-40"></div>
                    <div class="qrh-skeleton-line w-85"></div>
                    <div class="qrh-skeleton-line w-65"></div>
                </div>`;
        }
        return html;
    }

    /**
     * Trích xuất tên miền gọn (bỏ www.) từ URL để hiển thị trên Web Resource Chip
     * @param {string} rawUrl
     * @returns {string}
     */
    function extractDisplayDomain(rawUrl) {
        const str = String(rawUrl || '').trim();
        if (!str) {
            return '';
        }
        try {
            const parsed = new URL(str);
            return (parsed.hostname || '').replace(/^www\./i, '');
        } catch (e) {
            const match = str.match(/^https?:\/\/(?:www\.)?([^\/?#]+)/i);
            return match ? match[1] : '';
        }
    }

    /**
     * Dựng danh sách PDF Resource Chips gom trang theo từng tên file (dùng chung cho Quiz Study Hub & Chat RAG)
     * @param {Array} fileinfos
     * @returns {jQuery|null}
     */
    function buildPdfChips(fileinfos) {
        if (!Array.isArray(fileinfos) || fileinfos.length === 0) {
            return null;
        }
        const filesByName = new Map();
        fileinfos.forEach(function(fileinfo) {
            if (!fileinfo) {
                return;
            }
            const name = String(fileinfo.filename || '').trim();
            const url = String(fileinfo.fileurl || '').trim();
            if (!name && !url) {
                return;
            }
            const key = name || 'Tài liệu';
            if (!filesByName.has(key)) {
                filesByName.set(key, []);
            }
            filesByName.get(key).push({
                filename: key,
                fileurl: url,
                pagenumber: fileinfo.pagenumber
            });
        });
        if (filesByName.size === 0) {
            return null;
        }

        const section = $('<div>').addClass('qrh-pdf-section');
        section.append(
            $('<div>')
                .addClass('qrh-pdf-label')
                .html(`<i class="fa-solid fa-paperclip"></i> Tài liệu PDF tham khảo <span class="qrh-ref-count">${filesByName.size}</span>`)
        );
        const chipsWrap = $('<div>').addClass('qrh-pdf-chips');

        filesByName.forEach(function(pages, filename) {
            pages.sort(function(a, b) {
                return Number(a.pagenumber) - Number(b.pagenumber);
            });
            const uniquePages = [];
            pages.forEach(function(p) {
                const num = Number(p.pagenumber);
                if (!isNaN(num) && num > 0 && uniquePages.indexOf(num) === -1) {
                    uniquePages.push(num);
                }
            });
            const pageLabel = uniquePages.length > 0 ? `Tr. ${uniquePages.join(', ')}` : 'PDF';
            const fileUrl = pages[0].fileurl || '#';
            const chip = $('<a>')
                .addClass('qrh-pdf-chip')
                .attr('href', fileUrl)
                .attr('target', '_blank')
                .attr('rel', 'noopener noreferrer')
                .attr('title', `${filename} (${pageLabel})`);
            chip.append($('<i>').addClass('fa-solid fa-file-pdf'));
            chip.append($('<span>').addClass('qrh-pdf-name').text(filename));
            chip.append($('<span>').addClass('qrh-page-pill').text(pageLabel));
            chip.append($('<i>').addClass('fa-solid fa-arrow-up-right-from-square qrh-chip-ext'));
            chipsWrap.append(chip);
        });

        section.append(chipsWrap);
        return section;
    }

    /**
     * Dựng danh sách Web Search Resource Chips đồng bộ giao diện với PDF Resource Chips
     * @param {Array} webinfos
     * @returns {jQuery|null}
     */
    function buildWebChips(webinfos) {
        if (!Array.isArray(webinfos) || webinfos.length === 0) {
            return null;
        }
        const uniqueWebs = [];
        const seenUrls = new Set();

        webinfos.forEach(function(webinfo) {
            if (!webinfo) {
                return;
            }
            const url = String(webinfo.url || '').trim();
            if (!url || !/^https?:\/\//i.test(url)) {
                return;
            }
            const dedupKey = url.split('#')[0].replace(/\/+$/, '').toLowerCase();
            if (seenUrls.has(dedupKey)) {
                return;
            }
            seenUrls.add(dedupKey);
            const domain = extractDisplayDomain(url);
            const title = String(webinfo.title || '').trim() || domain || url;
            uniqueWebs.push({
                title: title,
                url: url,
                domain: domain
            });
        });

        if (uniqueWebs.length === 0) {
            return null;
        }

        const section = $('<div>').addClass('qrh-web-section');
        section.append(
            $('<div>')
                .addClass('qrh-web-label')
                .html(`<i class="fa-solid fa-globe"></i> Nguồn tham khảo web <span class="qrh-ref-count">${uniqueWebs.length}</span>`)
        );
        const chipsWrap = $('<div>').addClass('qrh-web-chips');

        uniqueWebs.forEach(function(item) {
            const tooltip = item.domain ? `${item.title} (${item.domain})` : item.title;
            const chip = $('<a>')
                .addClass('qrh-web-chip')
                .attr('href', item.url)
                .attr('target', '_blank')
                .attr('rel', 'noopener noreferrer')
                .attr('title', tooltip);
            chip.append($('<i>').addClass('fa-solid fa-globe'));
            chip.append($('<span>').addClass('qrh-web-title').text(item.title));
            if (item.domain) {
                chip.append($('<span>').addClass('qrh-domain-pill').text(item.domain));
            }
            chip.append($('<i>').addClass('fa-solid fa-arrow-up-right-from-square qrh-chip-ext'));
            chipsWrap.append(chip);
        });

        section.append(chipsWrap);
        return section;
    }

    /**
     * Chuyển đổi tab hiển thị trong Quiz Study Hub
     * @param {jQuery} hub
     * @param {string} tabKey - 'all' | 'reminders' | 'schedule' | 'docs'
     * @param {boolean} shouldScroll
     */
    function switchQuizHubTab(hub, tabKey, shouldScroll = false) {
        if (!hub || !hub.length) {
            return;
        }
        const state = hub.data('qrhState');
        if (state) {
            state.activeTab = tabKey;
        }

        hub.find('.qrh-tab').each(function() {
            const $btn = $(this);
            const isActive = $btn.data('tab') === tabKey;
            $btn.toggleClass('is-active', isActive).attr('aria-selected', isActive ? 'true' : 'false');
        });

        hub.find('.qrh-section').each(function() {
            const $sec = $(this);
            const secKey = $sec.data('section');
            const show = (tabKey === 'all' || secKey === tabKey);
            if (show) {
                $sec.removeClass('is-hidden');
                if (!prefersReducedMotion()) {
                    $sec.removeClass('is-entering');
                    // Trigger reflow nhẹ để phát lại animation chuyển tab
                    if ($sec[0]) {
                        void $sec[0].offsetWidth;
                    }
                    $sec.addClass('is-entering');
                }
            } else {
                $sec.addClass('is-hidden').removeClass('is-entering');
            }
        });

        if (shouldScroll && chatWindow && chatWindow.length && chatWindow.scrollTop() > 120) {
            chatWindow.animate({ scrollTop: 0 }, 180);
        }
    }

    /**
     * Đồng bộ số liệu KPI trên Hero Banner và bộ đếm trên thanh tab của Quiz Study Hub
     * @param {jQuery} hub
     */
    function updateQuizHubStats(hub) {
        if (!hub || !hub.length) {
            return;
        }
        const state = hub.data('qrhState');
        if (!state) {
            return;
        }

        // 1. KPI Nhắc nhở / Khẩn cấp
        const urgentChip = hub.find('.qrh-kpi-chip[data-jump-tab="reminders"]');
        const urgentVal = urgentChip.find('.qrh-kpi-value-row');
        const urgentLabel = urgentChip.find('.qrh-kpi-label');
        urgentChip.removeClass('has-alert is-complete');
        if (!state.remindersLoaded) {
            urgentVal.text('—');
            urgentLabel.text('Đang kiểm tra');
        } else if (state.urgentCount > 0) {
            urgentChip.addClass('has-alert');
            urgentVal.html(`<span class="qrh-pulse-dot"></span><span>${state.urgentCount}</span>`);
            urgentLabel.text('Khẩn cấp');
        } else if (state.totalQuizzes > 0) {
            urgentVal.html(`<i class="fa-solid fa-bell"></i><span>${state.totalQuizzes}</span>`);
            urgentLabel.text('Quiz đang mở');
        } else {
            urgentChip.addClass('is-complete');
            urgentVal.html('<i class="fa-solid fa-circle-check"></i><span>0</span>');
            urgentLabel.text('Đúng tiến độ');
        }

        // 2. KPI Lịch đề xuất
        const schedChip = hub.find('.qrh-kpi-chip[data-jump-tab="schedule"]');
        const schedVal = schedChip.find('.qrh-kpi-value-row');
        schedChip.removeClass('is-complete');
        if (!state.scheduleLoaded) {
            schedVal.text('—');
        } else if (state.totalSchedules > 0) {
            if (state.savedSchedules >= state.totalSchedules) {
                schedChip.addClass('is-complete');
            }
            schedVal.html(`<i class="fa-regular fa-calendar-check"></i><span>${state.savedSchedules}/${state.totalSchedules}</span>`);
        } else {
            schedVal.html('<i class="fa-regular fa-calendar"></i><span>0</span>');
        }

        // 3. KPI Tài liệu ôn tập
        const docsChip = hub.find('.qrh-kpi-chip[data-jump-tab="docs"]');
        const docsVal = docsChip.find('.qrh-kpi-value-row');
        if (!state.docsLoaded) {
            docsVal.text('—');
        } else {
            const newDot = state.newDocsCount > 0 ? '<span class="qrh-new-dot" title="Có tài liệu mới"></span>' : '';
            docsVal.html(`<i class="fa-solid fa-book-open"></i><span>${state.totalDocsCount}</span>${newDot}`);
        }

        // 4. Bộ đếm trên từng Tab
        hub.find('.qrh-tab-count[data-count-for="reminders"]').text(state.remindersLoaded ? state.totalQuizzes : '…');
        hub.find('.qrh-tab-count[data-count-for="schedule"]').text(state.scheduleLoaded ? state.totalSchedules : '…');
        hub.find('.qrh-tab-count[data-count-for="docs"]').text(state.docsLoaded ? state.totalDocsCount : '…');
        hub.find('.qrh-tab[data-tab="docs"] .qrh-tab-dot').toggleClass('d-none', !(state.docsLoaded && state.newDocsCount > 0));

        // 5. Mở khóa nút Làm mới khi cả 3 khu vực đã tải xong
        if (state.remindersLoaded && state.scheduleLoaded && state.docsLoaded) {
            hub.find('.qrh-refresh-btn').prop('disabled', false).removeClass('is-spinning');
        }
    }

    /**
     * Dựng khung Quiz Study Hub hoàn chỉnh (Tab mặc định: 'all')
     * @param {number} sessionToken
     * @returns {jQuery}
     */
    function buildQuizHubShell(sessionToken) {
        const hub = $(`
            <div id="quiz-reminder-hub" class="qrh-shell" data-hub-token="${sessionToken}">
                <div class="qrh-hero">
                    <div class="qrh-hero-top">
                        <div class="qrh-hero-brand">
                            <span class="qrh-hero-icon"><i class="fa-solid fa-graduation-cap"></i></span>
                            <div class="qrh-hero-heading">
                                <h6 class="qrh-hero-title">Nhắc nhở Quiz</h6>
                                <span class="qrh-hero-subtitle">
                                    <i class="fa-regular fa-clock"></i>
                                    <span class="qrh-updated-at">Đang đồng bộ dữ liệu...</span>
                                </span>
                            </div>
                        </div>
                        <button type="button" class="qrh-refresh-btn is-spinning" disabled title="Làm mới nhắc nhở Quiz">
                            <i class="fa-solid fa-rotate-right"></i>
                            <span>Làm mới</span>
                        </button>
                    </div>
                    <div class="qrh-kpi-grid">
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="reminders" title="Xem mục Nhắc nhở">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Đang kiểm tra</span>
                        </button>
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="schedule" title="Xem mục Lịch làm đề xuất">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Lịch đã lưu</span>
                        </button>
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="docs" title="Xem mục Tài liệu ôn tập">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Tài liệu ôn</span>
                        </button>
                    </div>
                </div>

                <div class="qrh-tabs-wrap">
                    <div class="qrh-tabs" role="tablist" aria-label="Phân mục Nhắc nhở Quiz">
                        <button type="button" class="qrh-tab is-active" role="tab" aria-selected="true" data-tab="all">
                            <span class="qrh-tab-label">Tất cả</span>
                        </button>
                        <button type="button" class="qrh-tab" role="tab" aria-selected="false" data-tab="reminders">
                            <span class="qrh-tab-label">Nhắc nhở</span>
                            <span class="qrh-tab-count" data-count-for="reminders">…</span>
                        </button>
                        <button type="button" class="qrh-tab" role="tab" aria-selected="false" data-tab="schedule">
                            <span class="qrh-tab-label">Lịch làm</span>
                            <span class="qrh-tab-count" data-count-for="schedule">…</span>
                        </button>
                        <button type="button" class="qrh-tab" role="tab" aria-selected="false" data-tab="docs">
                            <span class="qrh-tab-label">Tài liệu</span>
                            <span class="qrh-tab-count" data-count-for="docs">…</span>
                            <span class="qrh-tab-dot d-none" aria-label="Có tài liệu mới"></span>
                        </button>
                    </div>
                </div>

                <section class="qrh-section" data-section="reminders">
                    <div class="qrh-section-head">
                        <div class="qrh-section-title-group">
                            <span class="qrh-section-icon is-reminders"><i class="fa-solid fa-bell"></i></span>
                            <h6 class="qrh-section-title">Nhắc nhở sắp hạn</h6>
                        </div>
                        <span class="qrh-section-meta" data-meta-for="reminders">Đang tải...</span>
                    </div>
                    <div class="qrh-section-body" data-body-for="reminders">
                        ${createHubSkeleton(2)}
                    </div>
                </section>

                <section class="qrh-section" data-section="schedule">
                    <div class="qrh-section-head">
                        <div class="qrh-section-title-group">
                            <span class="qrh-section-icon is-schedule"><i class="fa-solid fa-calendar-days"></i></span>
                            <h6 class="qrh-section-title">Thời gian đề xuất</h6>
                        </div>
                        <span class="qrh-section-meta" data-meta-for="schedule">Đang tải...</span>
                    </div>
                    <div class="qrh-section-body" data-body-for="schedule">
                        ${createHubSkeleton(2)}
                    </div>
                </section>

                <section class="qrh-section" data-section="docs">
                    <div class="qrh-section-head">
                        <div class="qrh-section-title-group">
                            <span class="qrh-section-icon is-docs"><i class="fa-solid fa-book-open-reader"></i></span>
                            <h6 class="qrh-section-title">Tài liệu ôn tập đề xuất</h6>
                        </div>
                        <span class="qrh-section-meta" data-meta-for="docs">Đang tải...</span>
                    </div>
                    <div class="qrh-section-body" data-body-for="docs">
                        ${createHubSkeleton(1)}
                    </div>
                </section>
            </div>
        `);

        hub.data('qrhState', {
            activeTab: 'all',
            urgentCount: 0,
            totalQuizzes: 0,
            savedSchedules: 0,
            totalSchedules: 0,
            newDocsCount: 0,
            totalDocsCount: 0,
            remindersLoaded: false,
            scheduleLoaded: false,
            docsLoaded: false
        });

        hub.find('.qrh-tab').on('click', function() {
            switchQuizHubTab(hub, $(this).data('tab'), true);
        });

        hub.find('.qrh-kpi-chip').on('click', function() {
            const targetTab = $(this).data('jump-tab');
            if (targetTab) {
                switchQuizHubTab(hub, targetTab, true);
            }
        });

        hub.find('.qrh-refresh-btn').on('click', function() {
            handleQuizReminderClick();
        });

        return hub;
    }

    /**
     * Render Khu vực 1: Nhắc nhở Quiz với AI Coach Note và Priority Action Cards
     * @param {jQuery} hub
     * @param {Object} reminder
     */
    function renderQuizReminderSection(hub, reminder) {
        const state = hub.data('qrhState');
        const body = hub.find('[data-body-for="reminders"]');
        const meta = hub.find('[data-meta-for="reminders"]');
        body.empty();

        const formattedQuizzes = (reminder && Array.isArray(reminder.formatted_quizzes))
            ? reminder.formatted_quizzes
            : [];
        const responseText = (reminder && reminder.response) ? String(reminder.response).trim() : '';
        const updatedAt = (reminder && reminder.timecreated) ? reminder.timecreated : getCurrentTime();

        hub.find('.qrh-updated-at').text(`Cập nhật lúc ${formatShortVnDateTime(updatedAt)}`);

        let urgentCount = 0;
        formattedQuizzes.forEach(function(q) {
            if (Number(q.severity_level) === 1) {
                urgentCount++;
            }
        });

        state.urgentCount = urgentCount;
        state.totalQuizzes = formattedQuizzes.length;
        state.remindersLoaded = true;

        if (formattedQuizzes.length === 0) {
            meta.text('Hoàn thành');
            const msg = responseText || 'Bạn không có bài quiz nào cần nhắc nhở.';
            body.append(`
                <div class="qrh-empty-card is-positive">
                    <span class="qrh-empty-icon"><i class="fa-solid fa-circle-check"></i></span>
                    <p class="qrh-empty-title">Tuyệt vời! Bạn đang theo kịp tiến độ</p>
                    <p class="qrh-empty-text">${escapeHtml(msg)}</p>
                </div>
            `);
            updateQuizHubStats(hub);
            return;
        }

        meta.text(`${formattedQuizzes.length} bài đang mở`);

        // Lời nhắn mở đầu & kết từ trợ lý AI
        const coachLines = responseText
            .split('\n')
            .map(function(line) { return line.trim(); })
            .filter(function(line) { return line !== ''; });

        if (coachLines.length > 0) {
            const coachHtml = coachLines.map(function(line) {
                return `<p>${escapeHtml(line)}</p>`;
            }).join('');
            body.append(`
                <div class="qrh-coach-note">
                    <i class="fa-solid fa-wand-magic-sparkles"></i>
                    <div class="qrh-coach-lines">${coachHtml}</div>
                </div>
            `);
        }

        const listEl = $('<div>').addClass('qrh-quiz-list');
        if (formattedQuizzes.length === 1) {
            listEl.addClass('is-single');
        }

        formattedQuizzes.forEach(function(quiz) {
            const level = Number(quiz.severity_level);
            let tierClass = 'is-planned';
            let badgeHtml = '<span class="qrh-urgency-badge is-planned"><i class="fa-regular fa-flag"></i> Kế hoạch</span>';
            if (level === 1) {
                tierClass = 'is-urgent';
                badgeHtml = '<span class="qrh-urgency-badge is-urgent"><span class="qrh-pulse-dot"></span> Khẩn cấp</span>';
            } else if (level === 0) {
                tierClass = 'is-soon';
                badgeHtml = '<span class="qrh-urgency-badge is-soon"><i class="fa-solid fa-bolt"></i> Sắp đến hạn</span>';
            }

            const parsed = parseQuizReminderContent(quiz.content);
            const countdownHtml = parsed.relativeText
                ? `<span class="qrh-countdown-chip"><i class="fa-regular fa-hourglass-half"></i> ${escapeHtml(parsed.relativeText)}</span>`
                : '';

            const metaParts = [];
            if (parsed.courseName) {
                metaParts.push(`<span class="qrh-meta-pill"><i class="fa-solid fa-book-bookmark"></i> ${escapeHtml(parsed.courseName)}</span>`);
            }
            if (parsed.deadlineText) {
                metaParts.push(`<span class="qrh-meta-pill"><i class="fa-regular fa-clock"></i> Hạn: ${escapeHtml(parsed.deadlineText)}</span>`);
            }

            const cmid = Number(quiz.course_module_id);
            const ctaHtml = cmid > 0
                ? `<a class="qrh-quiz-cta" href="${M.cfg.wwwroot}/mod/quiz/view.php?id=${cmid}" target="_blank" rel="noopener noreferrer">Làm bài <i class="fa-solid fa-arrow-up-right-from-square"></i></a>`
                : '';

            const card = $(`
                <article class="qrh-quiz-card ${tierClass}">
                    <div class="qrh-quiz-top">
                        <div class="qrh-badge-group">
                            ${badgeHtml}
                            ${countdownHtml}
                        </div>
                    </div>
                    <div class="qrh-quiz-name">${escapeHtml(parsed.quizName)}</div>
                    <div class="qrh-quiz-footer">
                        <div class="qrh-quiz-meta">${metaParts.join('')}</div>
                        ${ctaHtml}
                    </div>
                </article>
            `);
            listEl.append(card);
        });

        body.append(listEl);
        updateQuizHubStats(hub);
    }

    /**
     * Cập nhật đồng bộ trạng thái node timeline, status pill và nút thao tác lịch làm
     * @param {jQuery} itemEl
     * @param {jQuery} btnEl
     * @param {jQuery} statusPillEl
     * @param {string} action - 'add' | 'delete' | 'replace'
     */
    function updateHubScheduleItemUI(itemEl, btnEl, statusPillEl, action) {
        itemEl.removeClass('is-pending is-saved is-conflict');
        btnEl.removeClass('is-add is-delete is-replace');
        statusPillEl.removeClass('is-pending is-saved is-conflict');

        if (action === 'delete') {
            itemEl.addClass('is-saved');
            statusPillEl
                .addClass('is-saved')
                .html('<i class="fa-solid fa-circle-check"></i> Đã lên lịch');
            btnEl
                .addClass('is-delete')
                .data('action', 'delete')
                .html('<i class="fa-regular fa-trash-can"></i> Xóa khỏi lịch');
        } else if (action === 'replace') {
            itemEl.addClass('is-conflict');
            statusPillEl
                .addClass('is-conflict')
                .html('<i class="fa-solid fa-clock-rotate-left"></i> Đã có lịch cũ');
            btnEl
                .addClass('is-replace')
                .data('action', 'replace')
                .html('<i class="fa-solid fa-arrows-rotate"></i> Thay thế lịch cũ');
        } else {
            itemEl.addClass('is-pending');
            statusPillEl
                .addClass('is-pending')
                .html('<i class="fa-solid fa-wand-magic-sparkles"></i> Đề xuất AI');
            btnEl
                .addClass('is-add')
                .data('action', 'add')
                .html('<i class="fa-regular fa-calendar-plus"></i> Thêm vào lịch');
        }

        btnEl.prop('disabled', false);
    }

    /**
     * Render Khu vực 2: Lộ trình Thời gian Đề xuất (Visual Timeline + Calendar Date Tile)
     * @param {jQuery} hub
     * @param {Object|null} data
     */
    function renderQuizScheduleSection(hub, data) {
        const state = hub.data('qrhState');
        const body = hub.find('[data-body-for="schedule"]');
        const meta = hub.find('[data-meta-for="schedule"]');
        body.empty();

        const suggestions = (data && Array.isArray(data.suggestions)) ? data.suggestions : [];
        const title = (data && data.title) ? String(data.title).trim() : '';

        let savedCount = 0;
        suggestions.forEach(function(s) {
            if (Number(s.accepted) === 1) {
                savedCount++;
            }
        });

        state.savedSchedules = savedCount;
        state.totalSchedules = suggestions.length;
        state.scheduleLoaded = true;

        if (suggestions.length === 0) {
            meta.text('Chưa có lịch');
            body.append(`
                <div class="qrh-empty-card">
                    <span class="qrh-empty-icon"><i class="fa-regular fa-calendar-check"></i></span>
                    <p class="qrh-empty-title">Chưa có khung giờ cần sắp xếp</p>
                    <p class="qrh-empty-text">Khi có bài Quiz còn nhiều thời gian, trợ lý AI sẽ tự động đề xuất khung giờ làm phù hợp tại đây.</p>
                </div>
            `);
            updateQuizHubStats(hub);
            return;
        }

        meta.text(`${savedCount}/${suggestions.length} đã lưu`);

        if (title !== '') {
            body.append(`
                <div class="qrh-schedule-intro">
                    <i class="fa-regular fa-lightbulb"></i>
                    <span>${escapeHtml(title)}</span>
                </div>
            `);
        }

        const timeline = $('<div>').addClass('qrh-timeline');

        suggestions.forEach(function(suggestion) {
            const tile = formatCalendarTileParts(suggestion.suggestedtime);
            let initialAction = 'add';
            if (Number(suggestion.accepted) === 1) {
                initialAction = 'delete';
            } else if (suggestion.exists) {
                initialAction = 'replace';
            }

            const cmid = Number(suggestion.cmid || 0);
            const courseName = String(suggestion.coursename || '').trim();
            const openLinkHtml = cmid > 0
                ? `<a class="qrh-timeline-open-link" href="${M.cfg.wwwroot}/mod/quiz/view.php?id=${cmid}" target="_blank" rel="noopener noreferrer" title="Mở bài Quiz">Mở <i class="fa-solid fa-arrow-up-right-from-square"></i></a>`
                : '';
            const courseHtml = courseName !== ''
                ? `<div class="qrh-timeline-course"><i class="fa-solid fa-book-bookmark"></i> <span>${escapeHtml(courseName)}</span></div>`
                : '';

            const itemEl = $(`
                <div class="qrh-timeline-item">
                    <span class="qrh-timeline-node" aria-hidden="true"></span>
                    <div class="qrh-timeline-card">
                        <div class="qrh-date-tile" title="${escapeHtml(formatTimestamp(suggestion.suggestedtime))}">
                            <span class="qrh-date-tile-day">${escapeHtml(tile.weekday)}</span>
                            <span class="qrh-date-tile-date">${escapeHtml(tile.dateStr)}</span>
                            <span class="qrh-date-tile-time">${escapeHtml(tile.timeStr)}</span>
                        </div>
                        <div class="qrh-timeline-main">
                            <div class="qrh-timeline-head">
                                <div class="qrh-timeline-quiz-name">${escapeHtml(suggestion.quizname)}</div>
                                ${openLinkHtml}
                            </div>
                            ${courseHtml}
                            <div class="qrh-timeline-actions">
                                <span class="qrh-status-pill"></span>
                                <button type="button" class="qrh-cal-btn" data-id="${Number(suggestion.id)}"></button>
                            </div>
                        </div>
                    </div>
                </div>
            `);

            const btnEl = itemEl.find('.qrh-cal-btn');
            const statusPillEl = itemEl.find('.qrh-status-pill');
            updateHubScheduleItemUI(itemEl, btnEl, statusPillEl, initialAction);

            btnEl.on('click', function() {
                const clickedBtn = $(this);
                const action = clickedBtn.data('action');
                const suggestionId = Number(clickedBtn.data('id'));

                const methodMap = {
                    add: 'local_mychatbot_add_calendar_quiz_event',
                    delete: 'local_mychatbot_delete_calendar_quiz_event',
                    replace: 'local_mychatbot_replace_calendar_quiz_event'
                };
                const methodname = methodMap[action];
                if (!methodname) {
                    return;
                }

                const loadingLabel = action === 'delete'
                    ? 'Đang xóa...'
                    : (action === 'replace' ? 'Đang cập nhật...' : 'Đang thêm...');
                clickedBtn.prop('disabled', true).html(`<i class="fa-solid fa-spinner fa-spin"></i> ${loadingLabel}`);

                const nextAction = (action === 'delete') ? 'add' : 'delete';
                ajax.call([{
                    methodname: methodname,
                    args: { suggestionid: suggestionId },
                    done: function(response) {
                        notification.addNotification({
                            message: response.message,
                            type: response.status === 'success' ? 'success' : 'warning'
                        });
                        updateHubScheduleItemUI(itemEl, clickedBtn, statusPillEl, nextAction);
                        const nowSaved = hub.find('.qrh-timeline-item.is-saved').length;
                        state.savedSchedules = nowSaved;
                        meta.text(`${nowSaved}/${state.totalSchedules} đã lưu`);
                        updateQuizHubStats(hub);
                    },
                    fail: function(ex) {
                        notification.exception(ex);
                        updateHubScheduleItemUI(itemEl, clickedBtn, statusPillEl, action);
                    }
                }]);
            });

            timeline.append(itemEl);
        });

        body.append(timeline);
        updateQuizHubStats(hub);
    }

    /**
     * Render Khu vực 3: Tài liệu Ôn tập Đề xuất (Study Brief Cards + PDF Resource Chips)
     * @param {jQuery} hub
     * @param {Object|null} data
     */
    function renderQuizDocsSection(hub, data) {
        const state = hub.data('qrhState');
        const body = hub.find('[data-body-for="docs"]');
        const meta = hub.find('[data-meta-for="docs"]');
        body.empty();

        const newDocs = (data && Array.isArray(data.new)) ? data.new : [];
        const oldDocs = (data && Array.isArray(data.old)) ? data.old : [];
        const totalDocs = newDocs.length + oldDocs.length;

        state.newDocsCount = newDocs.length;
        state.totalDocsCount = totalDocs;
        state.docsLoaded = true;

        if (totalDocs === 0) {
            meta.text('Chưa có');
            body.append(`
                <div class="qrh-empty-card">
                    <span class="qrh-empty-icon"><i class="fa-solid fa-book-open"></i></span>
                    <p class="qrh-empty-title">Chưa có tài liệu ôn tập đề xuất</p>
                    <p class="qrh-empty-text">Hệ thống sẽ tự động gợi ý tài liệu liên quan khi bạn có Quiz khẩn cấp hoặc cần ôn lại kiến thức.</p>
                </div>
            `);
            updateQuizHubStats(hub);
            return;
        }

        if (newDocs.length > 0 && oldDocs.length > 0) {
            meta.text(`${newDocs.length} mới · ${oldDocs.length} đã xem`);
        } else if (newDocs.length > 0) {
            meta.text(`${newDocs.length} tài liệu mới`);
        } else {
            meta.text(`${oldDocs.length} tài liệu`);
        }

        const docList = $('<div>').addClass('qrh-doc-list');
        const orderedItems = [];
        newDocs.forEach(function(item) {
            orderedItems.push({ item: item, isNew: true });
        });
        oldDocs.forEach(function(item) {
            orderedItems.push({ item: item, isNew: false });
        });

        orderedItems.forEach(function(entry) {
            const item = entry.item;
            const isNew = entry.isNew;
            const shouldStartCollapsed = !isNew && totalDocs > 1;
            const card = $('<article>').addClass('qrh-doc-card');
            if (isNew) {
                card.addClass('is-new');
            }
            if (shouldStartCollapsed) {
                card.addClass('is-collapsed');
            }

            const badgeClass = isNew ? 'is-new' : 'is-old';
            const badgeText = isNew ? 'Mới' : 'Đã xem';
            const timeLabel = formatShortVnDateTime(item.timecreated || getCurrentTime());
            const toggleLabel = shouldStartCollapsed ? 'Xem chi tiết' : 'Thu gọn';
            const toggleIcon = shouldStartCollapsed ? 'fa-chevron-down' : 'fa-chevron-up';

            const head = $(`
                <div class="qrh-doc-head">
                    <div class="qrh-doc-head-left">
                        <span class="qrh-doc-badge ${badgeClass}">${badgeText}</span>
                        <span class="qrh-doc-time"><i class="fa-regular fa-clock"></i> ${escapeHtml(timeLabel)}</span>
                    </div>
                    <button type="button" class="qrh-doc-toggle-btn" aria-expanded="${shouldStartCollapsed ? 'false' : 'true'}">
                        <span>${toggleLabel}</span>
                        <i class="fa-solid ${toggleIcon}"></i>
                    </button>
                </div>
            `);

            head.find('.qrh-doc-toggle-btn').on('click', function() {
                const collapsedNow = card.toggleClass('is-collapsed').hasClass('is-collapsed');
                $(this)
                    .attr('aria-expanded', collapsedNow ? 'false' : 'true')
                    .html(collapsedNow
                        ? '<span>Xem chi tiết</span> <i class="fa-solid fa-chevron-down"></i>'
                        : '<span>Thu gọn</span> <i class="fa-solid fa-chevron-up"></i>');
            });

            const docBody = $('<div>').addClass('qrh-doc-body').html(item.content || '');
            card.append(head).append(docBody);

            const pdfChips = buildPdfChips(item.fileinfos);
            if (pdfChips) {
                card.append(pdfChips);
            }

            docList.append(card);
        });

        body.append(docList);
        updateQuizHubStats(hub);
    }
    /**
     * Kiểm tra phiên Assignment Reminder Hub hiện tại còn đang hiển thị trong chatWindow hay không
     * @param {jQuery} hub
     * @param {number} token
     * @returns {boolean}
     */
    function isAssignmentHubActive(hub, token) {
        return Boolean(
            token === quizHubSessionToken &&
            hub &&
            hub.length &&
            chatWindow &&
            chatWindow.length &&
            hub.closest('#chat-window').length > 0
        );
    }

    /**
     * Chuyển đổi tab hiển thị trong Assignment Reminder Hub
     * @param {jQuery} hub
     * @param {string} tabKey - 'all' | 'open' | 'upcoming'
     * @param {boolean} shouldScroll
     * @param {boolean} focusUrgent
     */
    function switchAssignmentHubTab(hub, tabKey, shouldScroll = false, focusUrgent = false) {
        if (!hub || !hub.length) {
            return;
        }
        const state = hub.data('arhState');
        if (state) {
            state.activeTab = tabKey;
        }

        hub.find('.qrh-tab').each(function() {
            const $btn = $(this);
            const isActive = $btn.data('tab') === tabKey;
            $btn.toggleClass('is-active', isActive).attr('aria-selected', isActive ? 'true' : 'false');
        });

        const overviewSlot = hub.find('[data-slot="overview"]');
        const replayEnter = function($el) {
            $el.removeClass('is-hidden');
            if (!prefersReducedMotion()) {
                $el.removeClass('is-entering');
                if ($el[0]) {
                    void $el[0].offsetWidth;
                }
                $el.addClass('is-entering');
            }
        };

        if (state && state.hasError) {
            overviewSlot.removeClass('is-hidden');
            hub.find('.qrh-section').addClass('is-hidden').removeClass('is-entering');
            return;
        }

        const showOverview = Boolean(
            tabKey === 'all' &&
            overviewSlot.children().length > 0
        );
        if (showOverview) {
            replayEnter(overviewSlot);
        } else {
            overviewSlot.addClass('is-hidden').removeClass('is-entering');
        }

        hub.find('.qrh-section').each(function() {
            const $sec = $(this);
            const secKey = $sec.data('section');
            let show = false;
            if (!state || !state.loaded) {
                show = (tabKey === 'all' || secKey === tabKey);
            } else if (tabKey === 'all') {
                if (state.totalCount === 0) {
                    show = false;
                } else if (secKey === 'open') {
                    show = state.openCount > 0;
                } else if (secKey === 'upcoming') {
                    show = state.upcomingCount > 0;
                }
            } else {
                show = (secKey === tabKey);
            }

            if (show) {
                replayEnter($sec);
            } else {
                $sec.addClass('is-hidden').removeClass('is-entering');
            }
        });

        if (focusUrgent && state && state.urgentCount > 0 && chatWindow && chatWindow.length) {
            const firstUrgent = hub.find('.qrh-section:not(.is-hidden) .qrh-quiz-card.is-urgent').first();
            if (firstUrgent.length) {
                const winTop = chatWindow.offset() ? chatWindow.offset().top : 0;
                const cardTop = firstUrgent.offset() ? firstUrgent.offset().top : 0;
                const targetScroll = Math.max(0, chatWindow.scrollTop() + (cardTop - winTop) - 72);
                chatWindow.animate({ scrollTop: targetScroll }, 200);
                return;
            }
        }

        if (shouldScroll && chatWindow && chatWindow.length && chatWindow.scrollTop() > 120) {
            chatWindow.animate({ scrollTop: 0 }, 180);
        }
    }

    /**
     * Đồng bộ số liệu KPI trên Hero Banner và bộ đếm trên thanh tab của Assignment Reminder Hub
     * @param {jQuery} hub
     */
    function updateAssignmentHubStats(hub) {
        if (!hub || !hub.length) {
            return;
        }
        const state = hub.data('arhState');
        if (!state) {
            return;
        }

        // 1. KPI Khẩn cấp / Tiến độ chung
        const priorityChip = hub.find('.qrh-kpi-chip[data-jump-tab="all"]');
        const priorityVal = priorityChip.find('.qrh-kpi-value-row');
        const priorityLabel = priorityChip.find('.qrh-kpi-label');
        priorityChip.removeClass('has-alert is-complete');
        if (!state.loaded) {
            priorityVal.text('—');
            priorityLabel.text('Đang kiểm tra');
        } else if (state.hasError) {
            priorityVal.html('<i class="fa-solid fa-triangle-exclamation"></i><span>!</span>');
            priorityLabel.text('Lỗi đồng bộ');
        } else if (state.urgentCount > 0) {
            priorityChip.addClass('has-alert');
            priorityVal.html(`<span class="qrh-pulse-dot"></span><span>${state.urgentCount}</span>`);
            priorityLabel.text('Khẩn cấp');
        } else if (state.totalCount > 0) {
            priorityVal.html(`<i class="fa-solid fa-bell"></i><span>${state.totalCount}</span>`);
            priorityLabel.text('Cần theo dõi');
        } else {
            priorityChip.addClass('is-complete');
            priorityVal.html('<i class="fa-solid fa-circle-check"></i><span>0</span>');
            priorityLabel.text('Đúng tiến độ');
        }

        // 2. KPI Đã mở nộp
        const openChip = hub.find('.qrh-kpi-chip[data-jump-tab="open"]');
        const openVal = openChip.find('.qrh-kpi-value-row');
        openChip.removeClass('is-complete');
        if (!state.loaded) {
            openVal.text('—');
        } else if (state.hasError) {
            openVal.text('—');
        } else {
            openVal.html(`<i class="fa-solid fa-file-arrow-up"></i><span>${state.openCount}</span>`);
        }

        // 3. KPI Sắp mở nộp
        const upcomingChip = hub.find('.qrh-kpi-chip[data-jump-tab="upcoming"]');
        const upcomingVal = upcomingChip.find('.qrh-kpi-value-row');
        upcomingChip.removeClass('is-complete');
        if (!state.loaded) {
            upcomingVal.text('—');
        } else if (state.hasError) {
            upcomingVal.text('—');
        } else {
            upcomingVal.html(`<i class="fa-solid fa-hourglass-start"></i><span>${state.upcomingCount}</span>`);
        }

        // 4. Bộ đếm trên thanh tab
        const showCounts = state.loaded && !state.hasError;
        hub.find('.qrh-tab-count[data-count-for="all"]').text(showCounts ? state.totalCount : (state.hasError ? '!' : '…'));
        hub.find('.qrh-tab-count[data-count-for="open"]').text(showCounts ? state.openCount : (state.hasError ? '!' : '…'));
        hub.find('.qrh-tab-count[data-count-for="upcoming"]').text(showCounts ? state.upcomingCount : (state.hasError ? '!' : '…'));

        // 5. Mở khóa nút Làm mới khi tải xong
        if (state.loaded) {
            hub.find('.qrh-refresh-btn').prop('disabled', false).removeClass('is-spinning');
        }
    }

    /**
     * Dựng thẻ bài tập đồng bộ giao diện với Priority Quiz Action Cards
     * @param {Object} assign - {content, course_module_id, severity_level}
     * @param {boolean} isUpcoming - true nếu là bài tập sắp mở nộp
     * @returns {jQuery}
     */
    function buildAssignmentCard(assign, isUpcoming) {
        const level = Number(assign && assign.severity_level);
        let tierClass = 'is-planned';
        let badgeHtml = '<span class="qrh-urgency-badge is-planned"><i class="fa-regular fa-flag"></i> Kế hoạch</span>';
        if (level === 1) {
            tierClass = 'is-urgent';
            badgeHtml = '<span class="qrh-urgency-badge is-urgent"><span class="qrh-pulse-dot"></span> Khẩn cấp</span>';
        } else if (level === 0) {
            tierClass = 'is-soon';
            badgeHtml = '<span class="qrh-urgency-badge is-soon"><i class="fa-solid fa-bolt"></i> Sắp đến hạn</span>';
        }

        const parsed = parseAssignmentReminderContent(assign ? assign.content : '');
        const topChips = [badgeHtml];
        if (isUpcoming) {
            const openChipText = parsed.openRelativeText || 'Chưa mở nộp';
            topChips.push(
                `<span class="arh-open-chip"><i class="fa-solid fa-lock-open"></i> ${escapeHtml(openChipText)}</span>`
            );
            if (parsed.relativeText) {
                topChips.push(
                    `<span class="qrh-countdown-chip"><i class="fa-regular fa-hourglass-half"></i> ${escapeHtml(parsed.relativeText)}</span>`
                );
            }
        } else if (parsed.relativeText) {
            topChips.push(
                `<span class="qrh-countdown-chip"><i class="fa-regular fa-hourglass-half"></i> ${escapeHtml(parsed.relativeText)}</span>`
            );
        }

        let windowBarHtml = '';
        if (isUpcoming && (parsed.openDateText || parsed.deadlineText)) {
            const points = [];
            if (parsed.openDateText) {
                points.push(`
                    <span class="arh-window-point is-open-time">
                        <i class="fa-regular fa-calendar-plus"></i>
                        <span>Mở nộp: <strong>${escapeHtml(parsed.openDateText)}</strong></span>
                    </span>
                `);
            }
            if (parsed.openDateText && parsed.deadlineText) {
                points.push('<span class="arh-window-arrow" aria-hidden="true"><i class="fa-solid fa-arrow-right"></i></span>');
            }
            if (parsed.deadlineText) {
                points.push(`
                    <span class="arh-window-point is-due-time">
                        <i class="fa-regular fa-clock"></i>
                        <span>Hạn: <strong>${escapeHtml(parsed.deadlineText)}</strong></span>
                    </span>
                `);
            }
            windowBarHtml = `<div class="arh-window-bar">${points.join('')}</div>`;
        }

        const metaParts = [];
        if (parsed.courseName) {
            metaParts.push(`<span class="qrh-meta-pill"><i class="fa-solid fa-book-bookmark"></i> ${escapeHtml(parsed.courseName)}</span>`);
        }
        if (!isUpcoming && parsed.deadlineText) {
            metaParts.push(`<span class="qrh-meta-pill"><i class="fa-regular fa-clock"></i> Hạn: ${escapeHtml(parsed.deadlineText)}</span>`);
        }

        const cmid = Number(assign && assign.course_module_id);
        let ctaHtml = '';
        if (cmid > 0) {
            const assignUrl = `${M.cfg.wwwroot}/mod/assign/view.php?id=${cmid}`;
            if (isUpcoming) {
                ctaHtml = `<a class="arh-cta-secondary" href="${assignUrl}" target="_blank" rel="noopener noreferrer">Xem chi tiết <i class="fa-solid fa-arrow-up-right-from-square"></i></a>`;
            } else {
                ctaHtml = `<a class="qrh-quiz-cta" href="${assignUrl}" target="_blank" rel="noopener noreferrer">Nộp bài <i class="fa-solid fa-arrow-up-right-from-square"></i></a>`;
            }
        }

        return $(`
            <article class="qrh-quiz-card arh-assign-card ${tierClass}${isUpcoming ? ' is-upcoming' : ''}">
                <div class="qrh-quiz-top">
                    <div class="qrh-badge-group">
                        ${topChips.join('')}
                    </div>
                </div>
                <div class="qrh-quiz-name">${escapeHtml(parsed.assignmentName)}</div>
                ${windowBarHtml}
                <div class="qrh-quiz-footer">
                    <div class="qrh-quiz-meta">${metaParts.join('')}</div>
                    ${ctaHtml}
                </div>
            </article>
        `);
    }

    /**
     * Dựng khung Assignment Reminder Hub hoàn chỉnh đồng bộ với Quiz Study Hub (Tab mặc định: 'all')
     * @param {number} sessionToken
     * @returns {jQuery}
     */
    function buildAssignmentHubShell(sessionToken) {
        const hub = $(`
            <div id="assignment-reminder-hub" class="qrh-shell arh-shell" data-hub-token="${sessionToken}">
                <div class="qrh-hero">
                    <div class="qrh-hero-top">
                        <div class="qrh-hero-brand">
                            <span class="qrh-hero-icon"><i class="fa-solid fa-file-circle-check"></i></span>
                            <div class="qrh-hero-heading">
                                <h6 class="qrh-hero-title">Nhắc nhở Assignment</h6>
                                <span class="qrh-hero-subtitle">
                                    <i class="fa-regular fa-clock"></i>
                                    <span class="qrh-updated-at">Đang đồng bộ dữ liệu...</span>
                                </span>
                            </div>
                        </div>
                        <button type="button" class="qrh-refresh-btn is-spinning" disabled title="Làm mới nhắc nhở Assignment">
                            <i class="fa-solid fa-rotate-right"></i>
                            <span>Làm mới</span>
                        </button>
                    </div>
                    <div class="qrh-kpi-grid">
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="all" title="Xem tổng quan nhắc nhở">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Đang kiểm tra</span>
                        </button>
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="open" title="Xem bài tập đã mở nộp">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Đã mở nộp</span>
                        </button>
                        <button type="button" class="qrh-kpi-chip" data-jump-tab="upcoming" title="Xem bài tập sắp mở nộp">
                            <span class="qrh-kpi-value-row">—</span>
                            <span class="qrh-kpi-label">Sắp mở nộp</span>
                        </button>
                    </div>
                </div>

                <div class="qrh-tabs-wrap">
                    <div class="qrh-tabs arh-tabs" role="tablist" aria-label="Phân mục Nhắc nhở Assignment">
                        <button type="button" class="qrh-tab is-active" role="tab" aria-selected="true" data-tab="all">
                            <span class="qrh-tab-label">Tất cả</span>
                            <span class="qrh-tab-count" data-count-for="all">…</span>
                        </button>
                        <button type="button" class="qrh-tab" role="tab" aria-selected="false" data-tab="open">
                            <span class="qrh-tab-label">Đã mở nộp</span>
                            <span class="qrh-tab-count" data-count-for="open">…</span>
                        </button>
                        <button type="button" class="qrh-tab" role="tab" aria-selected="false" data-tab="upcoming">
                            <span class="qrh-tab-label">Sắp mở nộp</span>
                            <span class="qrh-tab-count" data-count-for="upcoming">…</span>
                        </button>
                    </div>
                </div>

                <div class="arh-overview-slot is-hidden" data-slot="overview"></div>

                <section class="qrh-section" data-section="open">
                    <div class="qrh-section-head">
                        <div class="qrh-section-title-group">
                            <span class="qrh-section-icon is-assign-open"><i class="fa-solid fa-file-arrow-up"></i></span>
                            <h6 class="qrh-section-title">Đã mở nộp</h6>
                        </div>
                        <span class="qrh-section-meta" data-meta-for="open">Đang tải...</span>
                    </div>
                    <div class="qrh-section-body" data-body-for="open">
                        ${createHubSkeleton(2)}
                    </div>
                </section>

                <section class="qrh-section" data-section="upcoming">
                    <div class="qrh-section-head">
                        <div class="qrh-section-title-group">
                            <span class="qrh-section-icon is-assign-upcoming"><i class="fa-solid fa-calendar-day"></i></span>
                            <h6 class="qrh-section-title">Sắp mở nộp</h6>
                        </div>
                        <span class="qrh-section-meta" data-meta-for="upcoming">Đang tải...</span>
                    </div>
                    <div class="qrh-section-body" data-body-for="upcoming">
                        ${createHubSkeleton(1)}
                    </div>
                </section>
            </div>
        `);

        hub.data('arhState', {
            activeTab: 'all',
            urgentCount: 0,
            openCount: 0,
            upcomingCount: 0,
            totalCount: 0,
            loaded: false,
            hasError: false
        });

        hub.find('.qrh-tab').on('click', function() {
            switchAssignmentHubTab(hub, $(this).data('tab'), true, false);
        });

        hub.find('.qrh-kpi-chip').on('click', function() {
            const targetTab = $(this).data('jump-tab');
            if (targetTab) {
                switchAssignmentHubTab(hub, targetTab, true, targetTab === 'all');
            }
        });

        hub.find('.qrh-refresh-btn').on('click', function() {
            handleAssignmentReminderClick();
        });

        return hub;
    }

    /**
     * Render toàn bộ dữ liệu Assignment Reminder vào Assignment Reminder Hub
     * @param {jQuery} hub
     * @param {Object} reminder
     */
    function renderAssignmentHubContent(hub, reminder) {
        const state = hub.data('arhState');
        const overviewSlot = hub.find('[data-slot="overview"]');
        const openBody = hub.find('[data-body-for="open"]');
        const openMeta = hub.find('[data-meta-for="open"]');
        const upcomingBody = hub.find('[data-body-for="upcoming"]');
        const upcomingMeta = hub.find('[data-meta-for="upcoming"]');

        overviewSlot.empty();
        openBody.empty();
        upcomingBody.empty();

        const allowed = (reminder && Array.isArray(reminder.allowed_submission_assignments))
            ? reminder.allowed_submission_assignments
            : [];
        const notAllowed = (reminder && Array.isArray(reminder.not_allowed_submission_assignments))
            ? reminder.not_allowed_submission_assignments
            : [];
        const responseText = (reminder && reminder.response) ? String(reminder.response).trim() : '';
        const updatedAt = (reminder && reminder.timecreated) ? reminder.timecreated : getCurrentTime();

        hub.find('.qrh-updated-at').text(`Cập nhật lúc ${formatShortVnDateTime(updatedAt)}`);

        let urgentCount = 0;
        allowed.forEach(function(item) {
            if (Number(item && item.severity_level) === 1) {
                urgentCount++;
            }
        });
        notAllowed.forEach(function(item) {
            if (Number(item && item.severity_level) === 1) {
                urgentCount++;
            }
        });

        const totalCount = allowed.length + notAllowed.length;
        state.urgentCount = urgentCount;
        state.openCount = allowed.length;
        state.upcomingCount = notAllowed.length;
        state.totalCount = totalCount;
        state.loaded = true;
        state.hasError = false;

        // 1. Khu vực tổng quan (AI Coach Note hoặc Trạng thái trống tổng thể)
        if (totalCount === 0) {
            const msg = responseText || 'Bạn không có bài tập nào cần nhắc nhở.';
            const isNotEnrolled = msg.toLowerCase().indexOf('không tham gia') !== -1;
            if (isNotEnrolled) {
                overviewSlot.append(`
                    <div class="qrh-empty-card">
                        <span class="qrh-empty-icon"><i class="fa-solid fa-graduation-cap"></i></span>
                        <p class="qrh-empty-title">Chưa có khóa học đang theo học</p>
                        <p class="qrh-empty-text">${escapeHtml(msg)}</p>
                    </div>
                `);
            } else {
                overviewSlot.append(`
                    <div class="qrh-empty-card is-positive">
                        <span class="qrh-empty-icon"><i class="fa-solid fa-circle-check"></i></span>
                        <p class="qrh-empty-title">Tuyệt vời! Bạn đang theo kịp tiến độ</p>
                        <p class="qrh-empty-text">${escapeHtml(msg)}</p>
                    </div>
                `);
            }
        } else {
            const coachLines = responseText
                .split('\n')
                .map(function(line) { return line.trim(); })
                .filter(function(line) { return line !== ''; });

            if (coachLines.length > 0) {
                const coachHtml = coachLines.map(function(line) {
                    return `<p>${escapeHtml(line)}</p>`;
                }).join('');
                overviewSlot.append(`
                    <div class="qrh-coach-note">
                        <i class="fa-solid fa-wand-magic-sparkles"></i>
                        <div class="qrh-coach-lines">${coachHtml}</div>
                    </div>
                `);
            }
        }

        // 2. Khu vực Bài tập đã mở nộp
        if (allowed.length === 0) {
            openMeta.text('Chưa có');
            openBody.append(`
                <div class="qrh-empty-card${totalCount === 0 ? ' is-positive' : ''}">
                    <span class="qrh-empty-icon"><i class="fa-regular fa-folder-open"></i></span>
                    <p class="qrh-empty-title">Chưa có assignment nào đang mở nộp</p>
                    <p class="qrh-empty-text">Các assignment đã tới thời gian nộp bài sẽ hiển thị tại đây.</p>
                </div>
            `);
        } else {
            openMeta.text(`${allowed.length} bài đang mở`);
            const openList = $('<div>').addClass('qrh-quiz-list');
            if (allowed.length === 1) {
                openList.addClass('is-single');
            }
            allowed.forEach(function(assign) {
                openList.append(buildAssignmentCard(assign, false));
            });
            openBody.append(openList);
        }

        // 3. Khu vực Bài tập sắp mở nộp
        if (notAllowed.length === 0) {
            upcomingMeta.text('Chưa có');
            upcomingBody.append(`
                <div class="qrh-empty-card">
                    <span class="qrh-empty-icon"><i class="fa-regular fa-calendar"></i></span>
                    <p class="qrh-empty-title">Không có assignment nào sắp mở nộp</p>
                    <p class="qrh-empty-text">Các assignment chưa mở khung nộp nhưng sắp đến hạn sẽ được hiển thị tại đây.</p>
                </div>
            `);
        } else {
            upcomingMeta.text(`${notAllowed.length} bài sắp mở`);
            const upcomingList = $('<div>').addClass('qrh-quiz-list');
            if (notAllowed.length === 1) {
                upcomingList.addClass('is-single');
            }
            notAllowed.forEach(function(assign) {
                upcomingList.append(buildAssignmentCard(assign, true));
            });
            upcomingBody.append(upcomingList);
        }

        updateAssignmentHubStats(hub);
        switchAssignmentHubTab(hub, state.activeTab, false, false);
    }
    /**
     * check status Chatbot
     */
    function checkChatbotStatus() {
        if (isCheckingStatus) {
            return;
        }
        isCheckingStatus = true;
        // Xóa các tin nhắn trạng thái cũ
        // chatWindow.find(
        //     '.system-message.status-ok, .system-message.status-error, .system-message.info'
        // ).remove();
        deleteSystemMessages();
        showSystemMessage("Kiểm tra trạng thái chatbot...", "info");

        ajax.call([{
            methodname: 'local_mychatbot_check_status',
            args: {},
            done: function(data) {
                // chatWindow.find('.system-message.info').filter(function() {
                //     return $(this).text().includes("Kiểm tra trạng thái chatbot...");
                // }).remove();
                deleteSystemMessages();

                if (data && data.status === 'ok') {
                    showSystemMessage(data.message, "status-ok");

                    showWelcomeMessage(data.user_fullname);
                    // Tải danh sách tiêu đề cuộc trò chuyện
                    loadConversationTitles();
                }
                else {
                    showSystemMessage(data.message || 'Máy chủ Chatbot đang gặp vấn đề.', "status-error");
                }
            },
            fail: function(ex) {
                // chatWindow.find('.system-message.info').filter(function() {
                //     return $(this).text().includes("Kiểm tra trạng thái chatbot...");
                // }).remove();
                deleteSystemMessages();
                notification.exception(ex);
                showSystemMessage(`Lỗi khi kiểm tra trạng thái chatbot: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * check whether there are new reminders and add notification badge to chat actions menu
     */
    function checkNewReminders() {
        ajax.call([{
            methodname: 'local_mychatbot_check_new_reminders',
            args: {},
            done: function(data) {
                let num_all = 0;
                // Kiểm tra và thêm badge thông báo nếu có nhắc nhở mới cho quiz
                if (data && data.quiz && data.quiz !== 0) {
                    num_all = num_all + data.quiz;
                    $('#quiz-badge').text(data.quiz).removeClass('d-none');
                }
                // Kiểm tra và thêm badge thông báo nếu có nhắc nhở mới cho assignment
                if (data && data.assignment && data.assignment !== 0) {
                    num_all = num_all + data.assignment;
                    $('#assignment-badge').text(data.assignment).removeClass('d-none');
                }
                if (num_all !== 0) {
                    $('#general-badge').text(num_all).removeClass('d-none');
                }
            },
            fail: function(ex) {
                notification.exception(ex);
                showSystemMessage(`Lỗi khi kiểm tra nhắc nhở mới: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * hide/show chatbox
     */
    function toggleChatbot() {
        if (!chatbotContainer || !chatbotContainer.length) {
            return;
        }
        let isHidden = chatbotContainer.hasClass('d-none');
        if (isHidden) {
            checkNewReminders();
        }
        chatbotContainer.toggleClass('d-none');
        if (isHidden) {
            syncPanelSizeForCurrentState();
            if (isCheckingStatus === false) {
                checkChatbotStatus();
            }
            // Focus vào ô nhập liệu
            if (chatInput && chatInput.length) {
                setTimeout(function() {
                    autoGrowTextarea(chatInput[0], true);
                    chatInput.focus();
                }, 0);
            }
            // Update scroll and focus even if status is not checked
            if (chatWindow && chatWindow.length) {
                chatWindow.scrollTop(chatWindow.prop("scrollHeight"));
            }
        }
    }
    /**
     * adjust the height of the textarea based on its content.
     * @param {Object} textareaElement - Dom element of the textarea
     * @param {Boolean} forceSingleLine - if true, co textarea to 1 row.
     */
    function autoGrowTextarea(textareaElement, forceSingleLine = false) {
        if (!textareaElement) {
            return;
        }
        const textarea = $(textareaElement);
        const minHeight = parseInt(textarea.css('min-height'), 10);
        const maxHeight = parseInt(textarea.css('max-height'), 10);
        if (forceSingleLine) {
            textarea.height(minHeight);
            textarea.css('overflow-y', 'hidden');
            textarea.removeClass('has-scrollbar');
            return;
        }
        textarea.height('auto');
        let scrollHeight = textareaElement.scrollHeight;
        if (scrollHeight <= minHeight) {
            textarea.height(minHeight);
            textarea.css('overflow-y', 'hidden');
            textarea.removeClass('has-scrollbar');
        }
        else if (scrollHeight <= maxHeight) {
            textarea.height(scrollHeight);
            textarea.css('overflow-y', 'hidden');
            textarea.removeClass('has-scrollbar');
        }
        else {
            textarea.height(maxHeight);
            textarea.css('overflow-y', 'auto');
            textarea.addClass('has-scrollbar');
        }
    }
    /**
     * Send message to backend via AJAX
     */
    function sendMessage() {
        // Hủy mọi tác vụ chuyển đổi hội thoại đang chờ trước khi gửi tin nhắn mới
        cancelPendingConversationSwitch();
        // Xoá welcome message và system message đang hiển thị trên chat window
        deleteWelcomeMessage();
        deleteSystemMessages();

        if (inputMode == 'quiz') {
            if (!validateQuizRequestData()) {
                return;
            }
            processQuizGenerationRequest();
            return; // Dừng hàm tại đây, không chạy xuống phần chat bình thường
        }

        let message = chatInput.val().trim();
        if (!message) {
            showChatInputError();
            if (chatInput.is('textarea')) {
                autoGrowTextarea(chatInput[0], true);
            }
            return;
        }
        // Lấy timestamp 1 LẦN số nguyên unix timestamp (giây)
        const messageTime = getCurrentTime();
        // Hiển thị tin nhắn người dùng ngay lập tức
        showUserMessage(message, messageTime, true);
        // Hiệu ứng Chatbot đang xử lý yêu cầu
        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa-solid fa-robot text-primary"></i>
            </div>    
        `);
        appendMessage(loadingEffect, true);

        chatInput.val('');
        if (chatInput.is('textarea')) {
            autoGrowTextarea(chatInput[0], true);
        }

        // Gọi Web Service
        ajax.call([{
            methodname: 'local_mychatbot_send_message',
            args: {
                message: message,
                conversationid: currentConversationId,
                timecreated: messageTime // Gửi số nguyên thời gian lên server
            },
            done: function(data) {
                // Xóa hiệu ứng loading
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                // Dùng lại timestamp cũ cho tin nhắn của bot
                showBotMessage(data.response, data.fileinfos, data.websearchinfos, messageTime, true);
                if (data.newconversation.id !== -1) {
                    var newConv = data.newconversation;
                    // 1. Cập nhật ID hiện tại
                    currentConversationId = newConv.id;
                    // 2. Thêm tiêu đề mới vào sidebar
                    // true = thêm vào đầu
                    addConversationTitleToSidebar(newConv.id, newConv.title, true);
                    // 3. Đánh dấu tiêu đề đó là "active"
                    sidebarContent.find('.sidebar-item').removeClass('active');
                    sidebarContent.find('.sidebar-item[data-id="' + newConv.id + '"]').addClass('active');
                    // 4. Xử lý logic cho sidebar-empty và sidebar-content
                    if (NoConversation) {
                        // Đây là cuộc hội thoại đầu tiên
                        NoConversation = false;
                        // Nếu sidebar đang mở thì cần cập nhật d-none cho sidbar-empty và sidebar-content ngay
                        if (chatbotContainer.hasClass('sidebar-expanded')) {
                            sidebarEmpty.addClass('d-none');
                            sidebarContent.removeClass('d-none');
                        }
                    } else {
                        // Không phải cuộc hội thoại đầu tiên, không cần xử lý gì thêm
                    }
                }
            },
            fail: function(ex) {
                // Xóa hiệu ứng loading
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
                showSystemMessage(`Lỗi khi gửi tin nhắn: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Tắt viền loading của chatbot container khi toàn bộ 3 khu vực của Quiz Study Hub đã tải xong
     * @param {jQuery} hub
     */
    function finishQuizHubBorderIfReady(hub) {
        const state = hub ? hub.data('qrhState') : null;
        if (state && state.remindersLoaded && state.scheduleLoaded && state.docsLoaded) {
            chatbotContainer.addClass('no-before no-after');
        }
    }

    /**
     * Gọi API lấy tài liệu ôn tập cần cho quiz và đổ vào Khu vực 3 của Quiz Study Hub
     * @param {jQuery} hub
     * @param {number} sessionToken
     */
    function fetchDocNeededForQuizHub(hub, sessionToken) {
        ajax.call([{
            methodname: 'local_mychatbot_get_doc_needed_for_quiz',
            args: {},
            done: function(data) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                renderQuizDocsSection(hub, data);
                finishQuizHubBorderIfReady(hub);
            },
            fail: function(ex) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                const state = hub.data('qrhState');
                state.docsLoaded = true;
                hub.find('[data-meta-for="docs"]').text('Lỗi tải');
                hub.find('[data-body-for="docs"]').html(`
                    <div class="qrh-error-banner">
                        <i class="fa-solid fa-triangle-exclamation"></i>
                        <span>Không thể tải gợi ý tài liệu: ${escapeHtml(ex.message || 'Lỗi kết nối')}</span>
                    </div>
                `);
                updateQuizHubStats(hub);
                finishQuizHubBorderIfReady(hub);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Gọi API lấy danh sách khung giờ đề xuất và đổ vào Khu vực 2 của Quiz Study Hub
     * @param {jQuery} hub
     * @param {number} sessionToken
     */
    function fetchQuizSuggestionsForHub(hub, sessionToken) {
        ajax.call([{
            methodname: 'local_mychatbot_get_current_quiz_suggestions',
            args: {},
            done: function(data) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                renderQuizScheduleSection(hub, data);
                finishQuizHubBorderIfReady(hub);
            },
            fail: function(ex) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                const state = hub.data('qrhState');
                state.scheduleLoaded = true;
                hub.find('[data-meta-for="schedule"]').text('Lỗi tải');
                hub.find('[data-body-for="schedule"]').html(`
                    <div class="qrh-error-banner">
                        <i class="fa-solid fa-triangle-exclamation"></i>
                        <span>Không thể tải lộ trình thời gian đề xuất: ${escapeHtml(ex.message || 'Lỗi kết nối')}</span>
                    </div>
                `);
                updateQuizHubStats(hub);
                finishQuizHubBorderIfReady(hub);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Xử lý click nút Nhắc nhở quiz — mở Quiz Study Hub hợp nhất (tab mặc định: 'all')
     */
    function handleQuizReminderClick() {
        cancelPendingConversationSwitch();
        const sessionToken = ++quizHubSessionToken;

        // Dọn dẹp chat window
        chatWindow.empty();
        // Ẩn badge thông báo nếu đang hiện
        let quiz_badge_num = parseInt($('#quiz-badge').text(), 10);
        let general_badge_num = parseInt($('#general-badge').text(), 10);
        if (!isNaN(quiz_badge_num) && !isNaN(general_badge_num)) {
            let new_general_badge_num = general_badge_num - quiz_badge_num;
            if (new_general_badge_num <= 0) {
                $('#general-badge').text('').addClass('d-none');
            } else {
                $('#general-badge').text(new_general_badge_num);
            }
        }
        $('#quiz-badge').text('').addClass('d-none');

        // Đặt về trạng thái "không hội thoại"
        currentConversationId = 0;
        sidebarContent.find('.sidebar-item').removeClass('active');
        chatbotContainer.removeClass('no-before no-after');

        // Dựng ngay khung Quiz Study Hub kèm Skeleton Shimmer (tránh giật bố cục)
        const hub = buildQuizHubShell(sessionToken);
        chatWindow.append(hub);
        chatWindow.scrollTop(0);

        // Bước 1: Gọi API nhắc nhở quiz (bao gồm logic cooldown & cập nhật DB suggestion/doc)
        ajax.call([{
            methodname: 'local_mychatbot_get_quiz_reminder_history',
            args: {},
            done: function(reminder) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                renderQuizReminderSection(hub, reminder);

                const hasOpenQuizzes = Boolean(
                    reminder &&
                    Array.isArray(reminder.formatted_quizzes) &&
                    reminder.formatted_quizzes.length > 0
                );

                // Bước 2: Tải song song Đề xuất Thời gian làm và Tài liệu ôn tập
                if (hasOpenQuizzes) {
                    fetchQuizSuggestionsForHub(hub, sessionToken);
                } else {
                    renderQuizScheduleSection(hub, { title: '', suggestions: [] });
                }
                // Luôn tải tài liệu ôn tập kể cả khi không còn quiz mở (hỗ trợ quiz điểm thấp)
                fetchDocNeededForQuizHub(hub, sessionToken);
            },
            fail: function(ex) {
                if (!isQuizHubActive(hub, sessionToken)) {
                    return;
                }
                const state = hub.data('qrhState');
                state.remindersLoaded = true;
                state.scheduleLoaded = true;
                state.docsLoaded = true;

                hub.find('.qrh-updated-at').text('Không thể đồng bộ');
                hub.find('[data-meta-for="reminders"]').text('Lỗi tải');
                hub.find('[data-body-for="reminders"]').html(`
                    <div class="qrh-error-banner">
                        <i class="fa-solid fa-triangle-exclamation"></i>
                        <span>Lỗi khi lấy nhắc nhở quiz: ${escapeHtml(ex.message || 'Không thể kết nối máy chủ')}</span>
                    </div>
                `);
                renderQuizScheduleSection(hub, { title: '', suggestions: [] });
                renderQuizDocsSection(hub, { old: [], new: [] });
                updateQuizHubStats(hub);
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
            }
        }]);
    }
    /**
     * Xử lý click nút Nhắc nhở assignment — mở Assignment Reminder Hub đồng bộ với Quiz Study Hub
     */
    function handleAssignmentReminderClick() {
        cancelPendingConversationSwitch();
        const sessionToken = ++quizHubSessionToken;

        // Dọn dẹp chat window
        chatWindow.empty();
        // Ẩn badge thông báo nếu đang hiện
        let assignment_badge_num = parseInt($('#assignment-badge').text(), 10);
        let general_badge_num = parseInt($('#general-badge').text(), 10);
        if (!isNaN(assignment_badge_num) && !isNaN(general_badge_num)) {
            let new_general_badge_num = general_badge_num - assignment_badge_num;
            if (new_general_badge_num <= 0) {
                $('#general-badge').text('').addClass('d-none');
            } else {
                $('#general-badge').text(new_general_badge_num);
            }
        }
        $('#assignment-badge').text('').addClass('d-none');

        // Đặt về trạng thái "không hội thoại"
        currentConversationId = 0;
        sidebarContent.find('.sidebar-item').removeClass('active');
        chatbotContainer.removeClass('no-before no-after');

        // Dựng ngay khung Assignment Reminder Hub kèm Skeleton Shimmer (tránh giật bố cục)
        const hub = buildAssignmentHubShell(sessionToken);
        chatWindow.append(hub);
        chatWindow.scrollTop(0);

        // Gọi API lấy nhắc nhở Assignment (tôn trọng cooldown 60s ở Moodle PHP)
        ajax.call([{
            methodname: 'local_mychatbot_get_assignment_reminder_history',
            args: {},
            done: function(reminder) {
                if (!isAssignmentHubActive(hub, sessionToken)) {
                    return;
                }
                renderAssignmentHubContent(hub, reminder);
                chatbotContainer.addClass('no-before no-after');
            },
            fail: function(ex) {
                if (!isAssignmentHubActive(hub, sessionToken)) {
                    return;
                }
                const state = hub.data('arhState');
                state.loaded = true;
                state.hasError = true;

                hub.find('.qrh-updated-at').text('Không thể đồng bộ');
                hub.find('[data-meta-for="open"]').text('Lỗi tải');
                hub.find('[data-meta-for="upcoming"]').text('Lỗi tải');
                hub.find('[data-slot="overview"]').removeClass('is-hidden').html(`
                    <div class="qrh-error-banner">
                        <i class="fa-solid fa-triangle-exclamation"></i>
                        <span>Lỗi khi lấy nhắc nhở assignment: ${escapeHtml(ex.message || 'Không thể kết nối máy chủ')}</span>
                    </div>
                `);
                updateAssignmentHubStats(hub);
                switchAssignmentHubTab(hub, state.activeTab, false, false);
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
            }
        }]);
    }
    /**
     * Xử lý khi bắt đầu cuộc trò chuyện mới
     */
    function handleNewChat() {
        clearSwitchTimers();
        var switchToken = ++conversationSwitchToken;
        // Đặt lại ID cuộc trò chuyện
        currentConversationId = 0;
        // Xóa active & trạng thái loading trên sidebar
        sidebarContent.find('.sidebar-item').removeClass('active is-loading');
        chatbotContainer.addClass('no-before no-after');

        // Làm mờ nhẹ các tin nhắn cũ (nếu có) trước khi mở cuộc trò chuyện mới
        fadeOutChatWindow(switchToken, CONVERSATION_EXIT_MS).then(function() {
            if (switchToken !== conversationSwitchToken) {
                return;
            }
            if (chatWindow && chatWindow.length) {
                chatWindow.removeClass('is-switching-out').empty();
            }
            // Đặt lại cờ kiểm tra trạng thái
            isCheckingStatus = false;
            // Chạy lại checkChatbotStatus
            checkChatbotStatus();
        });
    }
    /**
     * Lấy Course ID hiện tại từ thuộc tính data-courseid của container,
     * kèm fallback an toàn từ ?id= chỉ khi đang ở trang /course/view.php (tránh nhầm cmid ở /mod/...).
     * @returns {number} courseId (> 1) hoặc 0 nếu đang ở Site Home / Dashboard
     */
    function getCurrentCourseId() {
        if (chatbotContainer && chatbotContainer.length) {
            let attrId = parseInt(chatbotContainer.attr('data-courseid'), 10);
            if (attrId && !isNaN(attrId) && attrId > 1) {
                return attrId;
            }
        }
        try {
            if (window.location && /\/course\/view\.php$/i.test(window.location.pathname || '')) {
                let params = new URLSearchParams(window.location.search || '');
                let urlId = parseInt(params.get('id'), 10);
                if (urlId && !isNaN(urlId) && urlId > 1) {
                    return urlId;
                }
            }
        } catch (e) {
            // Bỏ qua nếu môi trường không hỗ trợ URLSearchParams
        }
        return 0;
    }
    /**
     * Escape HTML cơ bản khi dựng nội dung phân tích động
     * @param {string} str - Chuỗi cần escape
     */
    function escapeHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }
    /**
     * Kiểm tra phiên Cài đặt Gợi ý Tài liệu Quiz của giảng viên còn đang hiển thị không
     * @param {jQuery} shell
     * @param {number} token
     * @returns {boolean}
     */
    function isQuizDocSettingsActive(shell, token) {
        return Boolean(
            token === quizHubSessionToken &&
            shell &&
            shell.length &&
            chatWindow &&
            chatWindow.length &&
            shell.closest('#chat-window').length > 0
        );
    }

    /**
     * Đồng bộ bộ đếm KPI (Khóa học / Đang bật / Đã tắt) và pill từng khóa trên giao diện Cài đặt Quiz
     * @param {jQuery} shell
     */
    function updateQuizDocSettingsStats(shell) {
        if (!shell || !shell.length) {
            return;
        }
        const state = shell.data('qdsState');
        if (!state || !Array.isArray(state.courses)) {
            return;
        }

        let enabledCount = 0;
        let disabledCount = 0;

        state.courses.forEach(function(course) {
            let courseEnabled = 0;
            const total = Array.isArray(course.quizzes) ? course.quizzes.length : 0;
            (course.quizzes || []).forEach(function(q) {
                if (q.allow_new_doc_suggest) {
                    enabledCount++;
                    courseEnabled++;
                } else {
                    disabledCount++;
                }
            });

            const card = shell.find(`.qds-course-card[data-courseid="${course.courseid}"]`);
            const pill = card.find('.qds-course-count-pill');
            if (pill.length) {
                pill
                    .text(total > 0 ? `${courseEnabled}/${total} bật` : '0 quiz')
                    .toggleClass('has-enabled', courseEnabled > 0);
            }
        });

        shell.find('[data-qds-kpi="courses"]').text(state.courses.length);
        shell.find('[data-qds-kpi="enabled"]').text(enabledCount);
        shell.find('[data-qds-kpi="disabled"]').text(disabledCount);
    }

    /**
     * Cập nhật giao diện trực quan của 1 dòng quiz (badge trạng thái + checkbox)
     * @param {jQuery} row
     * @param {boolean} allowed
     */
    function updateQuizDocRowUI(row, allowed) {
        const badge = row.find('.qds-status-badge');
        const checkbox = row.find('.qds-switch input[type="checkbox"]');
        checkbox.prop('checked', Boolean(allowed));
        if (allowed) {
            badge
                .removeClass('is-off')
                .addClass('is-on')
                .html('<i class="fa-solid fa-circle-check"></i> Cho phép gợi ý');
        } else {
            badge
                .removeClass('is-on')
                .addClass('is-off')
                .html('<i class="fa-solid fa-lock"></i> Đã tắt gợi ý');
        }
    }

    /**
     * Lọc danh sách khóa học & quiz theo từ khóa tìm kiếm và bộ lọc trạng thái (all | enabled | disabled)
     * @param {jQuery} shell
     */
    function applyQuizDocSettingsFilter(shell) {
        if (!shell || !shell.length) {
            return;
        }
        const state = shell.data('qdsState');
        if (!state) {
            return;
        }

        const query = String(state.search || '').trim().toLowerCase();
        const filterMode = state.filter || 'all';
        let visibleCourses = 0;

        shell.find('.qds-course-card').each(function() {
            const card = $(this);
            const courseName = String(card.data('coursename') || '').toLowerCase();
            const courseMatchesQuery = query !== '' && courseName.indexOf(query) !== -1;
            const rows = card.find('.qds-quiz-row');
            let visibleRows = 0;

            rows.each(function() {
                const row = $(this);
                const quizName = String(row.data('quizname') || '').toLowerCase();
                const isOn = row.find('.qds-switch input[type="checkbox"]').prop('checked');

                const matchesStatus = (
                    filterMode === 'all' ||
                    (filterMode === 'enabled' && isOn) ||
                    (filterMode === 'disabled' && !isOn)
                );
                const matchesSearch = (query === '' || courseMatchesQuery || quizName.indexOf(query) !== -1);

                const showRow = matchesStatus && matchesSearch;
                row.toggleClass('d-none', !showRow);
                if (showRow) {
                    visibleRows++;
                }
            });

            // Khi không lọc theo trạng thái và tên khóa khớp (hoặc chưa tìm kiếm), vẫn hiển thị khóa rỗng nếu filter === 'all'
            const isEmptyCourse = rows.length === 0;
            const showCard = visibleRows > 0 || (isEmptyCourse && filterMode === 'all' && (query === '' || courseMatchesQuery));
            card.toggleClass('d-none', !showCard);

            if (showCard) {
                visibleCourses++;
                if (query !== '' || filterMode !== 'all') {
                    card.removeClass('is-collapsed');
                }
            }
        });

        shell.find('.qds-filter-empty').toggleClass('d-none', visibleCourses > 0);
    }

    /**
     * Gọi API bật/tắt gợi ý tài liệu loại "new" cho 1 quiz (optimistic UI + tự rollback nếu lỗi)
     * @param {jQuery} shell
     * @param {Object} courseObj
     * @param {Object} quizObj
     * @param {jQuery} row
     * @param {boolean} targetAllowed
     */
    function toggleSingleQuizDocSetting(shell, courseObj, quizObj, row, targetAllowed) {
        const previousAllowed = Boolean(quizObj.allow_new_doc_suggest);
        const switchLabel = row.find('.qds-switch');
        const checkbox = switchLabel.find('input[type="checkbox"]');

        // Optimistic UI update
        quizObj.allow_new_doc_suggest = targetAllowed;
        updateQuizDocRowUI(row, targetAllowed);
        updateQuizDocSettingsStats(shell);
        switchLabel.addClass('is-saving');
        checkbox.prop('disabled', true);

        ajax.call([{
            methodname: 'local_mychatbot_update_quiz_doc_setting',
            args: {
                courseid: Number(courseObj.courseid),
                quizid: Number(quizObj.quizid),
                allow: Boolean(targetAllowed)
            },
            done: function(res) {
                switchLabel.removeClass('is-saving');
                checkbox.prop('disabled', false);
                if (res && res.message) {
                    notification.addNotification({
                        message: res.message,
                        type: 'success'
                    });
                }
                applyQuizDocSettingsFilter(shell);
            },
            fail: function(ex) {
                // Rollback trạng thái nếu lưu thất bại
                quizObj.allow_new_doc_suggest = previousAllowed;
                updateQuizDocRowUI(row, previousAllowed);
                updateQuizDocSettingsStats(shell);
                switchLabel.removeClass('is-saving');
                checkbox.prop('disabled', false);
                applyQuizDocSettingsFilter(shell);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Gọi API bật/tắt hàng loạt toàn bộ quiz trong 1 khóa học
     * @param {jQuery} shell
     * @param {Object} courseObj
     * @param {jQuery} card
     * @param {boolean} targetAllowed
     */
    function toggleCourseQuizDocSettings(shell, courseObj, card, targetAllowed) {
        if (!courseObj || !Array.isArray(courseObj.quizzes) || courseObj.quizzes.length === 0) {
            return;
        }
        const bulkButtons = card.find('.qds-bulk-btn');
        const switches = card.find('.qds-switch');
        const checkboxes = card.find('.qds-switch input[type="checkbox"]');

        bulkButtons.prop('disabled', true);
        switches.addClass('is-saving');
        checkboxes.prop('disabled', true);

        ajax.call([{
            methodname: 'local_mychatbot_update_quiz_doc_setting',
            args: {
                courseid: Number(courseObj.courseid),
                quizid: 0,
                allow: Boolean(targetAllowed)
            },
            done: function(res) {
                courseObj.quizzes.forEach(function(q) {
                    q.allow_new_doc_suggest = Boolean(targetAllowed);
                    const row = card.find(`.qds-quiz-row[data-quizid="${q.quizid}"]`);
                    if (row.length) {
                        updateQuizDocRowUI(row, targetAllowed);
                    }
                });
                updateQuizDocSettingsStats(shell);
                applyQuizDocSettingsFilter(shell);
                bulkButtons.prop('disabled', false);
                switches.removeClass('is-saving');
                checkboxes.prop('disabled', false);
                if (res && res.message) {
                    notification.addNotification({
                        message: res.message,
                        type: 'success'
                    });
                }
            },
            fail: function(ex) {
                bulkButtons.prop('disabled', false);
                switches.removeClass('is-saving');
                checkboxes.prop('disabled', false);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Định dạng giá trị ngưỡng phần trăm điểm thấp gọn gàng (65.00 -> "65", 65.50 -> "65.5")
     * @param {number} value
     * @returns {string}
     */
    function formatThresholdValue(value) {
        const num = Number(value);
        if (!Number.isFinite(num)) {
            return '65';
        }
        const rounded = Math.round(num * 100) / 100;
        return String(rounded);
    }

    /**
     * Parse và validate giá trị ngưỡng điểm thấp từ ô input
     * @param {string|number} raw
     * @param {number} minVal
     * @param {number} maxVal
     * @returns {number|null}
     */
    function parseThresholdInput(raw, minVal, maxVal) {
        const text = String(raw === undefined || raw === null ? '' : raw).trim().replace(',', '.');
        if (text === '') {
            return null;
        }
        const parsed = Number(text);
        if (!Number.isFinite(parsed) || parsed < minVal || parsed > maxVal) {
            return null;
        }
        return Math.round(parsed * 100) / 100;
    }

    /**
     * Đồng bộ trạng thái UI của cụm cài đặt ngưỡng điểm thấp trên 1 dòng quiz
     * @param {jQuery} row
     * @param {number} savedThreshold
     * @param {number} defaultThreshold
     */
    function updateQuizThresholdRowUI(row, savedThreshold, defaultThreshold) {
        const ctrl = row.find('.qds-threshold-ctrl');
        const input = row.find('.qds-threshold-input');
        const saveBtn = row.find('.qds-threshold-save-btn');
        const resetBtn = row.find('.qds-threshold-reset-btn');
        const normalizedSaved = Math.round(Number(savedThreshold) * 100) / 100;
        const normalizedDefault = Math.round(Number(defaultThreshold) * 100) / 100;
        const isCustom = Math.abs(normalizedSaved - normalizedDefault) >= 0.005;

        input.val(formatThresholdValue(normalizedSaved));
        ctrl.removeClass('is-dirty is-invalid is-saving').toggleClass('is-custom', isCustom);
        saveBtn
            .prop('disabled', true)
            .html('<i class="fa-solid fa-check"></i><span>Lưu</span>');
        resetBtn.toggleClass('d-none', !isCustom);
    }

    /**
     * Kiểm tra trạng thái dirty/invalid khi giảng viên nhập thay đổi ngưỡng điểm thấp trên 1 dòng quiz
     * @param {jQuery} shell
     * @param {Object} quizObj
     * @param {jQuery} row
     */
    function syncQuizThresholdDirtyState(shell, quizObj, row) {
        const state = shell.data('qdsState') || {};
        const minVal = Number.isFinite(state.minThreshold) ? state.minThreshold : 0;
        const maxVal = Number.isFinite(state.maxThreshold) ? state.maxThreshold : 99;
        const saved = Math.round(Number(quizObj.lowscore_threshold) * 100) / 100;
        const ctrl = row.find('.qds-threshold-ctrl');
        const input = row.find('.qds-threshold-input');
        const saveBtn = row.find('.qds-threshold-save-btn');

        const parsed = parseThresholdInput(input.val(), minVal, maxVal);
        if (parsed === null) {
            ctrl.addClass('is-invalid').removeClass('is-dirty');
            saveBtn
                .prop('disabled', true)
                .attr('title', `Nhập giá trị hợp lệ từ ${formatThresholdValue(minVal)}% đến ${formatThresholdValue(maxVal)}%`);
            return;
        }

        const isDirty = Math.abs(parsed - saved) >= 0.005;
        ctrl.removeClass('is-invalid').toggleClass('is-dirty', isDirty);
        saveBtn
            .prop('disabled', !isDirty)
            .attr('title', isDirty ? 'Lưu ngưỡng điểm thấp mới (Enter)' : 'Ngưỡng hiện tại đã được lưu');
    }

    /**
     * Gọi API lưu ngưỡng phần trăm điểm thấp cho 1 quiz và đồng bộ lại bản ghi lowscore của học viên
     * @param {jQuery} shell
     * @param {Object} courseObj
     * @param {Object} quizObj
     * @param {jQuery} row
     * @param {number} targetThreshold
     */
    function saveSingleQuizThreshold(shell, courseObj, quizObj, row, targetThreshold) {
        const state = shell.data('qdsState') || {};
        const minVal = Number.isFinite(state.minThreshold) ? state.minThreshold : 0;
        const maxVal = Number.isFinite(state.maxThreshold) ? state.maxThreshold : 99;
        const defaultThreshold = Number.isFinite(state.defaultThreshold) ? state.defaultThreshold : 65;

        const parsed = parseThresholdInput(targetThreshold, minVal, maxVal);
        if (parsed === null) {
            row.find('.qds-threshold-ctrl').addClass('is-invalid');
            return;
        }

        const previousThreshold = Math.round(Number(quizObj.lowscore_threshold) * 100) / 100;
        if (Math.abs(parsed - previousThreshold) < 0.005) {
            updateQuizThresholdRowUI(row, previousThreshold, defaultThreshold);
            return;
        }

        const ctrl = row.find('.qds-threshold-ctrl');
        const input = row.find('.qds-threshold-input');
        const saveBtn = row.find('.qds-threshold-save-btn');
        const resetBtn = row.find('.qds-threshold-reset-btn');

        ctrl.addClass('is-saving').removeClass('is-invalid');
        input.prop('disabled', true);
        saveBtn.prop('disabled', true).html('<i class="fa-solid fa-spinner fa-spin"></i>');
        resetBtn.prop('disabled', true);

        ajax.call([{
            methodname: 'local_mychatbot_update_quiz_lowscore_threshold',
            args: {
                courseid: Number(courseObj.courseid),
                quizid: Number(quizObj.quizid),
                threshold: parsed
            },
            done: function(res) {
                const savedVal = (res && Number.isFinite(Number(res.new_threshold)))
                    ? Number(res.new_threshold)
                    : parsed;
                quizObj.lowscore_threshold = savedVal;
                input.prop('disabled', false);
                resetBtn.prop('disabled', false);
                updateQuizThresholdRowUI(row, savedVal, defaultThreshold);
                if (res && res.message) {
                    notification.addNotification({
                        message: res.message,
                        type: 'success'
                    });
                }
            },
            fail: function(ex) {
                input.prop('disabled', false);
                resetBtn.prop('disabled', false);
                updateQuizThresholdRowUI(row, previousThreshold, defaultThreshold);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Gọi API áp dụng đồng loạt 1 ngưỡng điểm thấp cho toàn bộ quiz trong 1 khóa học
     * @param {jQuery} shell
     * @param {Object} courseObj
     * @param {jQuery} card
     * @param {number} targetThreshold
     */
    function saveCourseQuizThresholds(shell, courseObj, card, targetThreshold) {
        if (!courseObj || !Array.isArray(courseObj.quizzes) || courseObj.quizzes.length === 0) {
            return;
        }
        const state = shell.data('qdsState') || {};
        const minVal = Number.isFinite(state.minThreshold) ? state.minThreshold : 0;
        const maxVal = Number.isFinite(state.maxThreshold) ? state.maxThreshold : 99;
        const defaultThreshold = Number.isFinite(state.defaultThreshold) ? state.defaultThreshold : 65;

        const bulkWrap = card.find('.qds-bulk-threshold');
        const bulkInput = card.find('.qds-bulk-threshold-input');
        const bulkApplyBtn = card.find('.qds-bulk-threshold-btn');

        const parsed = parseThresholdInput(targetThreshold, minVal, maxVal);
        if (parsed === null) {
            bulkWrap.addClass('is-invalid');
            return;
        }
        bulkWrap.removeClass('is-invalid');

        const rowInputs = card.find('.qds-threshold-input');
        const rowSaveBtns = card.find('.qds-threshold-save-btn');
        const rowResetBtns = card.find('.qds-threshold-reset-btn');

        bulkInput.prop('disabled', true);
        bulkApplyBtn.prop('disabled', true).html('<i class="fa-solid fa-spinner fa-spin"></i>');
        rowInputs.prop('disabled', true);
        rowSaveBtns.prop('disabled', true);
        rowResetBtns.prop('disabled', true);

        ajax.call([{
            methodname: 'local_mychatbot_update_quiz_lowscore_threshold',
            args: {
                courseid: Number(courseObj.courseid),
                quizid: 0,
                threshold: parsed
            },
            done: function(res) {
                const savedVal = (res && Number.isFinite(Number(res.new_threshold)))
                    ? Number(res.new_threshold)
                    : parsed;
                bulkInput.val(formatThresholdValue(savedVal)).prop('disabled', false);
                bulkApplyBtn.prop('disabled', false).text('Áp dụng');
                rowInputs.prop('disabled', false);
                rowResetBtns.prop('disabled', false);

                courseObj.quizzes.forEach(function(q) {
                    q.lowscore_threshold = savedVal;
                    const row = card.find(`.qds-quiz-row[data-quizid="${q.quizid}"]`);
                    if (row.length) {
                        updateQuizThresholdRowUI(row, savedVal, defaultThreshold);
                    }
                });

                if (res && res.message) {
                    notification.addNotification({
                        message: res.message,
                        type: 'success'
                    });
                }
            },
            fail: function(ex) {
                bulkInput.prop('disabled', false);
                bulkApplyBtn.prop('disabled', false).text('Áp dụng');
                rowInputs.prop('disabled', false);
                rowResetBtns.prop('disabled', false);
                courseObj.quizzes.forEach(function(q) {
                    const row = card.find(`.qds-quiz-row[data-quizid="${q.quizid}"]`);
                    if (row.length) {
                        updateQuizThresholdRowUI(row, Number(q.lowscore_threshold), defaultThreshold);
                    }
                });
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Dựng khung giao diện Cài đặt Gợi ý Tài liệu Quiz cho giảng viên
     * @param {number} sessionToken
     * @returns {jQuery}
     */
    function buildQuizDocSettingsShell(sessionToken) {
        const shell = $(`
            <div id="quiz-doc-settings-hub" class="qds-shell" data-qds-token="${sessionToken}">
                <div class="qds-hero">
                    <div class="qds-hero-top">
                        <div class="qds-hero-brand">
                            <span class="qds-hero-icon"><i class="fa-solid fa-sliders"></i></span>
                            <div>
                                <h6 class="qds-hero-title">Cài đặt gợi ý tài liệu Quiz</h6>
                            </div>
                        </div>
                        <button type="button" class="qrh-refresh-btn is-spinning" disabled title="Tải lại danh sách Quiz">
                            <i class="fa-solid fa-rotate-right"></i>
                            <span>Làm mới</span>
                        </button>
                    </div>
                    <div class="qds-hero-note">
                        <i class="fa-solid fa-shield-halved"></i>
                        <span>
                            Bật/tắt gợi ý tài liệu <strong>trước khi làm bài</strong> (mặc định tắt) và tùy chỉnh
                            <strong>ngưỡng điểm thấp</strong> (mặc định <strong>65%</strong>) kích hoạt gợi ý ôn tập sau khi nộp bài.
                        </span>
                    </div>
                    <div class="qds-kpi-grid">
                        <button type="button" class="qds-kpi-chip" data-qds-filter="all" title="Xem tất cả">
                            <span class="qds-kpi-val"><i class="fa-solid fa-book"></i> <span data-qds-kpi="courses">—</span></span>
                            <span class="qds-kpi-label">Khóa học</span>
                        </button>
                        <button type="button" class="qds-kpi-chip" data-qds-filter="enabled" title="Lọc các Quiz đang bật">
                            <span class="qds-kpi-val"><i class="fa-solid fa-circle-check"></i> <span data-qds-kpi="enabled">—</span></span>
                            <span class="qds-kpi-label">Đang bật</span>
                        </button>
                        <button type="button" class="qds-kpi-chip" data-qds-filter="disabled" title="Lọc các Quiz đang tắt">
                            <span class="qds-kpi-val"><i class="fa-solid fa-lock"></i> <span data-qds-kpi="disabled">—</span></span>
                            <span class="qds-kpi-label">Đang tắt</span>
                        </button>
                    </div>
                </div>
                <div class="qds-toolbar">
                    <div class="qds-search-box">
                        <i class="fa-solid fa-magnifying-glass"></i>
                        <input type="text" class="qds-search-input" placeholder="Tìm theo tên khóa học hoặc tên Quiz..." aria-label="Tìm khóa học hoặc Quiz">
                    </div>
                    <div class="qds-filter-pills" role="tablist" aria-label="Lọc trạng thái Quiz">
                        <button type="button" class="qds-filter-pill is-active" data-filter="all">Tất cả</button>
                        <button type="button" class="qds-filter-pill" data-filter="enabled">Đang bật</button>
                        <button type="button" class="qds-filter-pill" data-filter="disabled">Đang tắt</button>
                    </div>
                </div>

                <div class="qds-course-list" data-qds-list>
                    ${createHubSkeleton(2)}
                </div>

                <div class="qds-filter-empty qrh-empty-card d-none">
                    <span class="qrh-empty-icon"><i class="fa-solid fa-filter-circle-xmark"></i></span>
                    <p class="qrh-empty-title">Không tìm thấy Quiz phù hợp</p>
                    <p class="qrh-empty-text">Thử xóa từ khóa tìm kiếm hoặc chuyển bộ lọc sang "Tất cả".</p>
                </div>
            </div>
        `);

        shell.data('qdsState', {
            courses: [],
            search: '',
            filter: 'all',
            defaultThreshold: 65,
            minThreshold: 0,
            maxThreshold: 99
        });

        const setFilterMode = function(mode) {
            const st = shell.data('qdsState');
            st.filter = mode;
            shell.find('.qds-filter-pill').each(function() {
                $(this).toggleClass('is-active', $(this).data('filter') === mode);
            });
            applyQuizDocSettingsFilter(shell);
        };

        shell.find('.qds-filter-pill').on('click', function() {
            setFilterMode($(this).data('filter'));
        });

        shell.find('.qds-kpi-chip').on('click', function() {
            const targetFilter = $(this).data('qds-filter');
            if (targetFilter) {
                setFilterMode(targetFilter);
            }
        });

        shell.find('.qds-search-input').on('input', function() {
            const st = shell.data('qdsState');
            st.search = $(this).val();
            applyQuizDocSettingsFilter(shell);
        });

        shell.find('.qrh-refresh-btn').on('click', function() {
            handleQuizDocSettingsClick();
        });

        return shell;
    }

    /**
     * Render danh sách khóa học và các bài Quiz kèm nút toggle trong Cài đặt Giảng viên
     * @param {jQuery} shell
     * @param {Object} data
     */
    function renderQuizDocSettingsCourses(shell, data) {
        const listEl = shell.find('[data-qds-list]');
        listEl.empty();

        const rawCourses = (data && Array.isArray(data.courses)) ? data.courses : [];
        const currentCourseId = getCurrentCourseId();

        // Đưa khóa học hiện tại (nếu giảng viên đang ở trong khóa) lên đầu danh sách
        const courses = rawCourses.slice().sort(function(a, b) {
            const aCurr = Number(a.courseid) === currentCourseId ? 1 : 0;
            const bCurr = Number(b.courseid) === currentCourseId ? 1 : 0;
            return bCurr - aCurr;
        });

        const state = shell.data('qdsState');
        state.courses = courses;
        state.defaultThreshold = (data && Number.isFinite(Number(data.default_lowscore_threshold)))
            ? Number(data.default_lowscore_threshold)
            : 65;
        state.minThreshold = (data && Number.isFinite(Number(data.min_lowscore_threshold)))
            ? Number(data.min_lowscore_threshold)
            : 0;
        state.maxThreshold = (data && Number.isFinite(Number(data.max_lowscore_threshold)))
            ? Number(data.max_lowscore_threshold)
            : 99;
        const defaultThreshold = state.defaultThreshold;
        const minThreshold = state.minThreshold;
        const maxThreshold = state.maxThreshold;

        shell.find('.qrh-refresh-btn').prop('disabled', false).removeClass('is-spinning');

        if (courses.length === 0) {
            listEl.append(`
                <div class="qrh-empty-card">
                    <span class="qrh-empty-icon"><i class="fa-solid fa-chalkboard-user"></i></span>
                    <p class="qrh-empty-title">Chưa có khóa học giảng dạy</p>
                    <p class="qrh-empty-text">Bạn hiện không có quyền giảng viên trên khóa học nào để cấu hình gợi ý tài liệu Quiz.</p>
                </div>
            `);
            updateQuizDocSettingsStats(shell);
            return;
        }

        const hasCurrentInList = courses.some(function(c) {
            return Number(c.courseid) === currentCourseId;
        });

        courses.forEach(function(course, index) {
            const isCurrent = Number(course.courseid) === currentCourseId;
            const quizzes = Array.isArray(course.quizzes) ? course.quizzes : [];
            const shouldExpand = isCurrent || (!hasCurrentInList && index === 0);

            const card = $(`
                <section class="qds-course-card ${isCurrent ? 'is-current-course' : ''} ${shouldExpand ? '' : 'is-collapsed'}"
                         data-courseid="${Number(course.courseid)}"
                         data-coursename="${escapeHtml(course.coursename)}">
                    <button type="button" class="qds-course-head" aria-expanded="${shouldExpand ? 'true' : 'false'}">
                        <div class="qds-course-head-left">
                            <span class="qds-course-icon"><i class="fa-solid fa-book-bookmark"></i></span>
                            <div class="qds-course-titles">
                                <span class="qds-course-name">${escapeHtml(course.coursename)}</span>
                                ${isCurrent ? '<span class="qds-current-tag">Khóa hiện tại</span>' : ''}
                            </div>
                        </div>
                        <div class="qds-course-head-right">
                            <span class="qds-course-count-pill"></span>
                            <i class="fa-solid fa-chevron-down qds-course-chevron"></i>
                        </div>
                    </button>
                    <div class="qds-course-body"></div>
                </section>
            `);

            card.find('.qds-course-head').on('click', function() {
                const collapsedNow = card.toggleClass('is-collapsed').hasClass('is-collapsed');
                $(this).attr('aria-expanded', collapsedNow ? 'false' : 'true');
            });

            const bodyEl = card.find('.qds-course-body');

            if (quizzes.length === 0) {
                bodyEl.append('<div class="qds-course-empty">Khóa học này chưa có bài Quiz nào.</div>');
            } else {
                const bulkBar = $(`
                    <div class="qds-bulk-bar">
                        <div class="qds-bulk-row">
                            <span>Thao tác nhanh (${quizzes.length} quiz)</span>
                            <div class="qds-bulk-actions">
                                <button type="button" class="qds-bulk-btn is-enable" data-bulk-allow="1">Bật tất cả</button>
                                <button type="button" class="qds-bulk-btn is-disable" data-bulk-allow="0">Tắt tất cả</button>
                            </div>
                        </div>
                        <div class="qds-bulk-row qds-bulk-threshold">
                            <span class="qds-bulk-threshold-label">
                                <i class="fa-solid fa-chart-line"></i>
                                Ngưỡng cả khóa
                            </span>
                            <div class="qds-bulk-threshold-controls">
                                <div class="qds-threshold-input-wrap is-compact">
                                    <span class="qds-threshold-op">&le;</span>
                                    <input type="number"
                                           class="qds-bulk-threshold-input"
                                           min="${minThreshold}"
                                           max="${maxThreshold}"
                                           step="1"
                                           value="${formatThresholdValue(defaultThreshold)}"
                                           aria-label="Áp dụng ngưỡng điểm thấp cho cả khóa ${escapeHtml(course.coursename)}">
                                    <span class="qds-threshold-unit">%</span>
                                </div>
                                <button type="button" class="qds-bulk-threshold-btn" title="Áp dụng ngưỡng điểm thấp cho toàn bộ quiz trong khóa học">Áp dụng</button>
                            </div>
                        </div>
                    </div>
                `);

                bulkBar.find('.qds-bulk-btn').on('click', function() {
                    const allowAll = $(this).data('bulk-allow') === 1;
                    toggleCourseQuizDocSettings(shell, course, card, allowAll);
                });

                const bulkThresholdInput = bulkBar.find('.qds-bulk-threshold-input');
                const bulkThresholdBtn = bulkBar.find('.qds-bulk-threshold-btn');
                bulkThresholdInput.on('input', function() {
                    const valid = parseThresholdInput($(this).val(), minThreshold, maxThreshold) !== null;
                    bulkBar.find('.qds-bulk-threshold').toggleClass('is-invalid', !valid);
                    bulkThresholdBtn.prop('disabled', !valid);
                });
                bulkThresholdInput.on('keydown', function(e) {
                    if (e.key === 'Enter') {
                        e.preventDefault();
                        saveCourseQuizThresholds(shell, course, card, $(this).val());
                    }
                });
                bulkThresholdBtn.on('click', function() {
                    saveCourseQuizThresholds(shell, course, card, bulkThresholdInput.val());
                });

                bodyEl.append(bulkBar);

                const quizListEl = $('<div>').addClass('qds-quiz-list');
                quizzes.forEach(function(quiz) {
                    const cmid = Number(quiz.cmid || 0);
                    const timeClose = Number(quiz.timeclose || 0);
                    const savedThreshold = Number.isFinite(Number(quiz.lowscore_threshold))
                        ? Number(quiz.lowscore_threshold)
                        : defaultThreshold;
                    quiz.lowscore_threshold = savedThreshold;

                    const deadlineLabel = timeClose > 0
                        ? `<i class="fa-regular fa-clock"></i> Đóng: ${escapeHtml(formatShortVnDateTime(timeClose))}`
                        : '<i class="fa-regular fa-clock"></i> Không giới hạn thời gian';
                    const hiddenBadge = quiz.visible === false
                        ? '<span class="qds-quiz-hidden-tag">Đang ẩn</span>'
                        : '';
                    const quizLinkHtml = cmid > 0
                        ? `<a class="qds-quiz-name" href="${M.cfg.wwwroot}/mod/quiz/view.php?id=${cmid}" target="_blank" rel="noopener noreferrer">${escapeHtml(quiz.quizname)}</a>`
                        : `<span class="qds-quiz-name">${escapeHtml(quiz.quizname)}</span>`;

                    const row = $(`
                        <div class="qds-quiz-row" data-quizid="${Number(quiz.quizid)}" data-quizname="${escapeHtml(quiz.quizname)}">
                            <div class="qds-quiz-top">
                                <div class="qds-quiz-info">
                                    <div class="qds-quiz-title-row">
                                        ${quizLinkHtml}
                                        ${hiddenBadge}
                                    </div>
                                    <div class="qds-quiz-meta">
                                        <span class="qds-status-badge"></span>
                                        <span>${deadlineLabel}</span>
                                    </div>
                                </div>
                                <label class="qds-switch" title="Bật/tắt gợi ý tài liệu trước khi làm bài">
                                    <input type="checkbox" role="switch" aria-label="Cho phép gợi ý tài liệu cho ${escapeHtml(quiz.quizname)}">
                                    <span class="qds-switch-slider"></span>
                                </label>
                            </div>
                            <div class="qds-threshold-row">
                                <span class="qds-threshold-label">
                                    <i class="fa-solid fa-chart-line"></i>
                                    Ngưỡng điểm thấp
                                </span>
                                <div class="qds-threshold-ctrl">
                                    <div class="qds-threshold-input-wrap">
                                        <span class="qds-threshold-op">&le;</span>
                                        <input type="number"
                                               class="qds-threshold-input"
                                               min="${minThreshold}"
                                               max="${maxThreshold}"
                                               step="1"
                                               value="${formatThresholdValue(savedThreshold)}"
                                               aria-label="Ngưỡng phần trăm điểm thấp cho ${escapeHtml(quiz.quizname)}">
                                        <span class="qds-threshold-unit">%</span>
                                    </div>
                                    <button type="button" class="qds-threshold-save-btn" disabled title="Lưu ngưỡng điểm thấp (Enter)">
                                        <i class="fa-solid fa-check"></i>
                                        <span>Lưu</span>
                                    </button>
                                    <button type="button" class="qds-threshold-reset-btn d-none" title="Đặt lại về mặc định ${formatThresholdValue(defaultThreshold)}%">
                                        <i class="fa-solid fa-rotate-left"></i>
                                    </button>
                                </div>
                            </div>
                        </div>
                    `);

                    updateQuizDocRowUI(row, Boolean(quiz.allow_new_doc_suggest));
                    updateQuizThresholdRowUI(row, savedThreshold, defaultThreshold);

                    row.find('.qds-switch input[type="checkbox"]').on('change', function() {
                        const targetAllowed = $(this).prop('checked');
                        toggleSingleQuizDocSetting(shell, course, quiz, row, targetAllowed);
                    });

                    const thresholdInput = row.find('.qds-threshold-input');
                    thresholdInput.on('input', function() {
                        syncQuizThresholdDirtyState(shell, quiz, row);
                    });
                    thresholdInput.on('keydown', function(e) {
                        if (e.key === 'Enter') {
                            e.preventDefault();
                            saveSingleQuizThreshold(shell, course, quiz, row, $(this).val());
                        } else if (e.key === 'Escape') {
                            e.preventDefault();
                            updateQuizThresholdRowUI(row, Number(quiz.lowscore_threshold), defaultThreshold);
                        }
                    });
                    row.find('.qds-threshold-save-btn').on('click', function() {
                        saveSingleQuizThreshold(shell, course, quiz, row, thresholdInput.val());
                    });
                    row.find('.qds-threshold-reset-btn').on('click', function() {
                        saveSingleQuizThreshold(shell, course, quiz, row, defaultThreshold);
                    });

                    quizListEl.append(row);
                });

                bodyEl.append(quizListEl);
            }

            listEl.append(card);
        });

        updateQuizDocSettingsStats(shell);
        applyQuizDocSettingsFilter(shell);
    }

    /**
     * Xử lý click mục "Cài đặt gợi ý tài liệu Quiz" trong menu giảng viên
     */
    function handleQuizDocSettingsClick() {
        cancelPendingConversationSwitch();
        const sessionToken = ++quizHubSessionToken;

        if (inputMode === 'quiz') {
            closeQuizMode();
        }

        chatWindow.empty();
        currentConversationId = 0;
        sidebarContent.find('.sidebar-item').removeClass('active');
        chatbotContainer.removeClass('no-before no-after');

        const shell = buildQuizDocSettingsShell(sessionToken);
        chatWindow.append(shell);
        chatWindow.scrollTop(0);

        ajax.call([{
            methodname: 'local_mychatbot_get_teacher_quiz_doc_settings',
            args: {},
            done: function(data) {
                if (!isQuizDocSettingsActive(shell, sessionToken)) {
                    return;
                }
                chatbotContainer.addClass('no-before no-after');
                renderQuizDocSettingsCourses(shell, data);
            },
            fail: function(ex) {
                if (!isQuizDocSettingsActive(shell, sessionToken)) {
                    return;
                }
                chatbotContainer.addClass('no-before no-after');
                shell.find('.qrh-refresh-btn').prop('disabled', false).removeClass('is-spinning');
                shell.find('[data-qds-list]').html(`
                    <div class="qrh-error-banner">
                        <i class="fa-solid fa-triangle-exclamation"></i>
                        <span>Không thể tải danh sách cài đặt Quiz: ${escapeHtml(ex.message || 'Lỗi kết nối')}</span>
                    </div>
                `);
                notification.exception(ex);
            }
        }]);
    }

    /**
     * Xử lý click nút Kiểm tra tiến độ khóa học
     */
    function handleCourseProgressClick() {
        cancelPendingConversationSwitch();
        // Dọn dẹp chat window và reset state
        chatWindow.empty();
        currentConversationId = 0;
        sidebarContent.find('.sidebar-item').removeClass('active');

        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa fa-robot"></i>
            </div>
        `);
        appendMessage(loadingEffect, true);

        let courseId = getCurrentCourseId();

        // Nếu đang ở trong một khóa học cụ thể (data-courseid > 1) thì phân tích ngay khóa học đó,
        // ngược lại gọi API lấy danh sách khóa học giảng viên phụ trách.
        if (courseId > 1) {
            // Gọi API để phân tích dữ liệu khóa học này (truy vấn DB Moodle -> gọi FastAPI)
            ajax.call([{
                methodname: 'local_mychatbot_analyze_course_progress',
                args: { courseid: courseId },
                done: function(data) {
                    loadingEffect.remove();
                    chatbotContainer.addClass('no-before no-after');
                    if (data && data.response && data.chartdata) {
                        showProgressMessage(data);
                    } else {
                        showSystemMessage("Không nhận được phản hồi phân tích.", "status-error");
                    }
                },
                fail: function(ex) {
                    loadingEffect.remove();
                    chatbotContainer.addClass('no-before no-after');
                    notification.exception(ex);
                    showSystemMessage(`Lỗi phân tích tiến độ: (${ex.message})`, "status-error");
                }
            }]);
        }
        else {
            // Ngược lại, Gọi API lấy danh sách khóa học mà người dùng là giảng viên
            ajax.call([{
                methodname: 'local_mychatbot_get_teacher_courses',
                args: {},
                done: function(data) {
                    loadingEffect.remove();
                    chatbotContainer.addClass('no-before no-after');

                    if (data && data.courses && data.courses.length > 0) {
                        showTeacherCourses(data.courses);
                    }
                    else {
                        let declineMsgContainer = $('<div>')
                            .addClass('d-flex flex-column mt-5');
                        let icon = $('<i>')
                            .addClass('fa-solid fa-face-sad-tear align-self-center')
                            .css('font-size', '3rem');
                        let declineMsg = $('<p>')
                            .addClass('decline-message')
                            .text("Bạn không giảng dạy khóa học nào.");

                        declineMsgContainer.append(icon).append(declineMsg);
                        chatWindow.append(declineMsgContainer);
                    }
                },
                fail: function(ex) {
                    loadingEffect.remove();
                    chatbotContainer.addClass('no-before no-after');
                    notification.exception(ex);
                    showSystemMessage(`Lỗi khi lấy danh sách khóa học: (${ex.message})`, "status-error");
                }
            }]);
        }
    }
    /**
     * Hiển thị danh sách khóa học để người dùng chọn
     * @param {Array} courses - Danh sách khóa học
     */
    function showTeacherCourses(courses) {
        const botMessageWrapper = $('<div>').addClass('bot-message-wrapper');
        const botAvatarIcon = $('<i>').addClass('fa-solid fa-robot mr-2');
        const botMessageContent = $('<div>').addClass('bot-message');

        botMessageContent.html('<p>Chọn một khóa học để xem tiến độ:</p>');

        // Tạo container chứa các nút khóa học
        const courseList = $('<div>').addClass('course-selection-list d-flex flex-column mt-2');

        courses.forEach(function(course) {
            const btn = $('<button>')
                .addClass('btn btn-outline-primary btn-sm m-1 course-select-btn')
                .text(course.fullname)
                .data('courseid', course.id)
                .data('coursename', course.fullname);

            btn.on('click', function() {
                // Vô hiệu hóa tất cả các nút để tránh click đúp
                $('.course-select-btn').prop('disabled', true);

                let cid = $(this).data('courseid');
                let cname = $(this).data('coursename');
                handleCourseSelection(cid, cname);
                $('.course-select-btn').prop('disabled', false);
            });
            courseList.append(btn);
        });

        botMessageContent.append(courseList);

        const formattedTime = formatTimestamp(getCurrentTime());
        botMessageContent.append($('<div>').addClass('timestamp').text(formattedTime));

        botMessageWrapper.append(botAvatarIcon).append(botMessageContent);
        appendMessage(botMessageWrapper, true);
    }
    /**
     * Xử lý khi giảng viên chọn 1 khóa học cụ thể để xem tiến độ
     * @param {number} courseId - ID của khóa học
     * @param {string} courseName - Tên của khóa học
     */
    function handleCourseSelection(courseId, courseName) {
        // Hiển thị tin nhắn như thể người dùng vừa gõ vào
        showUserMessage(`Kiểm tra tiến độ khóa: ${courseName}`, getCurrentTime(), true);

        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa fa-robot"></i>
            </div>
        `);
        appendMessage(loadingEffect, true);

        // Gọi API để phân tích dữ liệu khóa học này (truy vấn DB Moodle -> gọi FastAPI)
        ajax.call([{
            methodname: 'local_mychatbot_analyze_course_progress',
            args: { courseid: courseId },
            done: function(data) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                if (data && data.response && data.chartdata) {
                    showProgressMessage(data);
                } else {
                    showSystemMessage("Không nhận được phản hồi phân tích.", "status-error");
                }
            },
            fail: function(ex) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
                showSystemMessage(`Lỗi phân tích tiến độ: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Xử lý gọi API lấy phân tích chi tiết của 1 học viên
     * @param {number} courseId - ID của khóa học
     * @param {number} userId - ID của học viên
     * @param {string} studentName - Tên của học viên (dùng để hiển thị trong tin nhắn người dùng)
     */
    function handleStudentProgressClick(courseId, userId, studentName) {
        showUserMessage(`Phân tích chi tiết học viên: ${studentName}`, getCurrentTime(), true);

        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa fa-robot"></i>
            </div>
        `);
        appendMessage(loadingEffect, true);

        ajax.call([{
            methodname: 'local_mychatbot_analyze_student_progress',
            args: { courseid: courseId, userid: userId },
            done: function(data) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');

                if (data && data.response) {
                    showStudentAnalysisMessage(data);
                }
            },
            fail: function(ex) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
                showSystemMessage(`Lỗi phân tích học viên: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Hiển thị phân tích chi tiết học viên (Hồ sơ rủi ro ML + Nhận xét AI + Tài liệu gợi ý)
     * @param {Object} data - Dữ liệu trả về từ local_mychatbot_analyze_student_progress
     */
    function showStudentAnalysisMessage(data) {
        const botMessageWrapper = $('<div>').addClass('bot-message-wrapper');
        const botAvatarIcon = $('<i>').addClass('fa-solid fa-robot mr-2');
        const botMessageContent = $('<div>').addClass('bot-message');

        const rp = data.risk_profile || {};
        const tier = rp.risk_tier || 'low';
        const tierLabel = tier === 'high' ? 'Nguy cơ cao' : (tier === 'medium' ? 'Cần chú ý' : 'Ổn định');
        const gradeStr = (rp.grade_percent !== null && rp.grade_percent !== undefined) ? `${rp.grade_percent}%` : 'Chưa có điểm';
        const classAvgStr = (rp.class_avg_percent !== null && rp.class_avg_percent !== undefined)
            ? `${rp.class_avg_percent}%`
            : '—';
        const hasCompBaseline = rp.has_completion_baseline !== false;
        const compStr = hasCompBaseline ? `${rp.completion_percent || 0}%` : '—';
        const compTitle = (hasCompBaseline && rp.overall_completion_percent !== null && rp.overall_completion_percent !== undefined)
            ? `title="Tiến độ tổng toàn khóa: ${rp.overall_completion_percent}%"`
            : '';
        const inactiveStr = rp.never_accessed
            ? (rp.in_grace_period ? 'Mới ghi danh' : 'Chưa truy cập')
            : `${rp.days_inactive || 0} ngày`;

        let basisNoteHtml = '';
        if (rp.evaluation_basis === 'engagement_only') {
            const noteText = (rp.submitted_ungraded_count && rp.submitted_ungraded_count > 0)
                ? 'Đã nộp bài đến hạn (đang chờ giảng viên chấm điểm).'
                : 'Chưa có hoạt động đến hạn để chấm điểm — đang đánh giá theo mức độ truy cập.';
            basisNoteHtml = `<div class="small text-muted mb-1">${escapeHtml(noteText)}</div>`;
        } else if (rp.evaluation_basis === 'early_graded') {
            basisNoteHtml = '<div class="small text-muted mb-1">Đánh giá dựa trên hoạt động học viên đã làm sớm trước hạn.</div>';
        }

        let reasonsHtml = '';
        if (rp.risk_reasons && rp.risk_reasons.length > 0) {
            reasonsHtml = '<div class="risk-reasons-wrap mt-1">' +
                rp.risk_reasons.map(r => `<span class="risk-reason-chip">${escapeHtml(r)}</span>`).join('') +
                '</div>';
        }

        const riskCardHtml = `
            <div class="analytics-section-card mb-2">
                <div class="d-flex justify-content-between align-items-center mb-1">
                    <strong>Hồ sơ rủi ro ML</strong>
                    <span class="risk-badge risk-${escapeHtml(tier)}">${tierLabel} (${rp.risk_score || 0}/100)</span>
                </div>
                ${basisNoteHtml}
                <div class="analytics-kpi-grid student-kpi-grid">
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Điểm hiện tại</span>
                        <span class="kpi-value">${gradeStr}</span>
                    </div>
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">TB lớp</span>
                        <span class="kpi-value">${classAvgStr}</span>
                    </div>
                    <div class="analytics-kpi-card" ${compTitle}>
                        <span class="kpi-label">Hoàn thành</span>
                        <span class="kpi-value">${compStr}</span>
                    </div>
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Vắng mặt</span>
                        <span class="kpi-value">${inactiveStr}</span>
                    </div>
                </div>
                ${reasonsHtml}
            </div>
        `;
        botMessageContent.append(riskCardHtml);

        const formattedText = data.response.replace(/\n/g, '<br>').replace(/(<br>\s*)+/g, '<br>');
        botMessageContent.append($('<p>').html(formattedText));

        if (data.recommended_docs && data.recommended_docs.length > 0) {
            const docsCard = $('<div class="analytics-section-card mt-2"></div>');
            docsCard.append('<h6 class="mb-1">Tài liệu đề xuất ôn tập:</h6>');
            const ul = $('<ul class="mb-0 pl-3"></ul>');
            data.recommended_docs.forEach(doc => {
                const safeName = escapeHtml(doc.filename);
                const link = $('<a>').attr('href', doc.fileurl)
                    .attr('target', '_blank')
                    .attr('rel', 'noopener noreferrer')
                    .text(safeName);
                const li = $('<li class="attachment-item"></li>').text(`Trang ${doc.pagenumber} - `).append(link);
                ul.append(li);
            });
            docsCard.append(ul);
            botMessageContent.append(docsCard);
        }

        const formattedTime = formatTimestamp(getCurrentTime());
        botMessageContent.append($('<div>').addClass('timestamp').text(formattedTime));
        botMessageWrapper.append(botAvatarIcon).append(botMessageContent);
        appendMessage(botMessageWrapper, true);
    }
    /**
     * Format badge thay đổi delta KPI
     * @param {number} val - Giá trị delta (có thể âm hoặc dương)
     * @param {string} suffix - Chuỗi đuôi (ví dụ: '%', 'HV', ...)
     * @param {boolean} invertGood - Nếu true, giá trị dương sẽ được coi là xấu và giá trị âm là tốt
     * @returns {string} HTML của badge delta
     */
    function formatDeltaBadge(val, suffix = '', invertGood = false) {
        if (val === null || val === undefined || val === 0) {
            return '';
        }
        const isPositive = val > 0;
        const isGood = invertGood ? !isPositive : isPositive;
        const arrow = isPositive ? '↑' : '↓';
        const cls = isGood ? 'delta-good' : 'delta-bad';
        return `<span class="kpi-delta ${cls}">${arrow} ${Math.abs(val)}${suffix}</span>`;
    }
    /**
     * Hiển thị báo cáo tiến độ đa tín hiệu của khóa học (KPIs, BarChart, Trend, Bottleneck, Risk Students, RAG Docs)
     * @param {Object} progress_data - Dữ liệu tiến độ phản hồi từ Moodle/FastAPI
     */
    function showProgressMessage(progress_data) {
        const botMessageWrapper = $('<div>').addClass('bot-message-wrapper');
        const botAvatarIcon = $('<i>').addClass('fa-solid fa-robot mr-2');
        const botMessageContent = $('<div>').addClass('bot-message');

        // 1. Strip KPIs tổng quan (có nhận thức phạm vi thời gian)
        const kpis = progress_data.kpis;
        const evalScope = progress_data.evaluation_scope || null;
        if (kpis) {
            const hasGradedData = kpis.has_graded_data !== false;
            const hasCompBaseline = kpis.has_completion_baseline !== false;
            const meanGradeDisplay = hasGradedData
                ? `${kpis.mean_grade}% ${formatDeltaBadge(kpis.mean_grade_delta, '%')}`
                : '—';
            const avgCompDisplay = hasCompBaseline
                ? `${kpis.avg_completion}% ${formatDeltaBadge(kpis.avg_completion_delta, '%')}`
                : '—';

            let scopeNoteHtml = '';
            if (evalScope && evalScope.total_activities > 0) {
                const openTotal = (evalScope.open_activities || 0) + (evalScope.due_soon_activities || 0);
                const extraParts = [];
                if (openTotal > 0) {
                    extraParts.push(`${openTotal} đang mở`);
                }
                if (evalScope.upcoming_activities > 0) {
                    extraParts.push(`${evalScope.upcoming_activities} chưa mở`);
                }
                if (evalScope.no_deadline_activities > 0) {
                    extraParts.push(`${evalScope.no_deadline_activities} không giới hạn hạn`);
                }
                const extraStr = extraParts.length > 0 ? ` (${extraParts.join(', ')})` : '';
                scopeNoteHtml = `<div class="small text-muted mb-2">Phạm vi đánh giá: <strong>${evalScope.due_activities}/${evalScope.total_activities}</strong> hoạt động đã đến hạn${escapeHtml(extraStr)}.</div>`;
            }

            const kpiHtml = `
                <div class="analytics-kpi-grid mb-1">
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Điểm TB lớp</span>
                        <span class="kpi-value">${meanGradeDisplay}</span>
                    </div>
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Hoàn thành</span>
                        <span class="kpi-value">${avgCompDisplay}</span>
                    </div>
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Vắng >= 7 ngày</span>
                        <span class="kpi-value">${kpis.inactive_7d_count} HV</span>
                    </div>
                    <div class="analytics-kpi-card">
                        <span class="kpi-label">Nguy cơ cao</span>
                        <span class="kpi-value text-danger">
                            ${kpis.high_risk_count} HV ${formatDeltaBadge(kpis.high_risk_delta, '', true)}
                        </span>
                    </div>
                </div>
                ${scopeNoteHtml}
            `;
            botMessageContent.append(kpiHtml);
        }

        // 2. Nhận xét sư phạm từ AI
        const formattedText = progress_data.response.replace(/\n/g, '<br>').replace(/(<br>\s*)+/g, '<br>');
        const botParagraph = $('<p>').html(formattedText);
        botMessageContent.append(botParagraph);

        // 3. Biểu đồ phân bố điểm hiện có
        const chartdata = progress_data.chartdata;
        const chartWrapper = $('<div>').addClass('chart-wrapper d-flex justify-content-center my-2');
        const chartContent = $('<div>').addClass('chart-message');

        const title = $('<h6>').text('Phân bố điểm theo tiến độ đến hạn').addClass('mb-3 text-center border-bottom pb-2');
        chartContent.append(title);
        const chartContainer = $('<div>').addClass('progress-chart-container d-flex justify-content-around align-items-end');

        const createColumn = (label, percent, colorClass, tooltipText) => {
            const col = $('<div>').addClass('chart-col d-flex flex-column align-items-center position-relative');
            if (tooltipText) {
                const tooltip = $('<div>').addClass('chart-tooltip').html(tooltipText);
                col.append(tooltip);
                col.addClass('has-tooltip');
            }

            const barWrapper = $('<div>').addClass('bar-wrapper');
            const bar = $('<div>').addClass(`bar ${colorClass}`).css('height', `${percent}%`);
            barWrapper.append(bar);

            const percentLabel = $('<span>').addClass('font-weight-bold small mb-1').text(`${percent}%`);
            const textLabel = $('<span>').addClass('small text-muted mt-1').text(label);

            col.append(percentLabel).append(barWrapper).append(textLabel);
            return col;
        };

        if (chartdata.good_percent > 0) {
            chartContainer.append(createColumn('Tốt (>=80%)', chartdata.good_percent, 'bg-success', chartdata.top_names));
        }
        if (chartdata.average_percent > 0) {
            chartContainer.append(createColumn('TB (40-79%)', chartdata.average_percent, 'bg-warning', null));
        }
        if (chartdata.poor_percent > 0) {
            chartContainer.append(createColumn('Yếu (<40%)', chartdata.poor_percent, 'bg-danger', chartdata.bottom_names));
        }
        if (chartdata.no_grade_percent > 0) {
            chartContainer.append(createColumn('Chưa có điểm', chartdata.no_grade_percent, 'bg-secondary', null));
        }

        chartWrapper.append(chartContent.append(chartContainer));
        botMessageContent.append(chartWrapper);

        // 4. Xu hướng snapshot theo thời gian (nếu >= 2 mốc)
        const trends = progress_data.trend_history || [];
        if (trends.length >= 2) {
            const trendCard = $('<div class="analytics-section-card my-2"></div>');
            trendCard.append('<h6 class="mb-2">Xu hướng điểm TB qua các mốc kiểm tra</h6>');
            const trendBars = $('<div class="trend-bars"></div>');
            trends.forEach(pt => {
                const p = getVnDateParts(pt.timecreated);
                const dateLabel = `${parseInt(p.day, 10)}/${parseInt(p.month, 10)}`;
                const h = Math.max(8, Math.min(100, pt.mean_grade || 0));
                trendBars.append(`
                    <div
                        class="trend-bar-col"
                        title="Điểm TB: ${pt.mean_grade}% | Hoàn thành: ${pt.avg_completion}% | Nguy cơ cao: ${pt.high_risk_count}"
                    >
                        <span class="trend-val">${pt.mean_grade}%</span>
                        <div class="trend-bar-track"><div class="trend-bar-fill" style="height:${h}%"></div></div>
                        <span class="trend-date">${dateLabel}</span>
                    </div>
                `);
            });
            trendCard.append(trendBars);
            botMessageContent.append(trendCard);
        }

        // 5. Hoạt động gây nghẽn (Bottlenecks)
        const bottlenecks = progress_data.bottlenecks || [];
        if (bottlenecks.length > 0) {
            const bnCard = $('<div class="analytics-section-card my-2"></div>');
            bnCard.append('<h6 class="mb-2">Hoạt động gây nghẽn cần chú ý</h6>');
            bottlenecks.forEach(b => {
                const modPath = b.activity_type === 'assign' ? 'assign' : 'quiz';
                const modUrl = `${M.cfg.wwwroot}/mod/${modPath}/view.php?id=${b.course_module_id}`;
                bnCard.append(`
                    <div class="bottleneck-item">
                        <div>
                            <a href="${modUrl}" target="_blank" rel="noopener noreferrer"><strong>${escapeHtml(b.name)}</strong></a>
                            <div class="small text-muted">${escapeHtml(b.reason)}</div>
                        </div>
                    </div>
                `);
            });
            botMessageContent.append(bnCard);
        }

        // 6. Danh sách học viên cảnh báo sớm (ML Risk Prediction) - click để xem chi tiết
        const riskStudents = (progress_data.risk_students || []).filter(r => r.risk_tier !== 'low').slice(0, 6);
        const courseId = progress_data.courseid || getCurrentCourseId();
        if (riskStudents.length > 0 && courseId > 1) {
            const riskCard = $('<div class="analytics-section-card my-2"></div>');
            riskCard.append('<h6 class="mb-2">Cảnh báo sớm học viên (Click để xem chi tiết)</h6>');
            riskStudents.forEach(rs => {
                const tierLabel = rs.risk_tier === 'high' ? 'Cao' : 'Trung bình';
                const gradeTxt = (rs.grade_percent !== null && rs.grade_percent !== undefined)
                    ? `${rs.grade_percent}%`
                    : 'Chưa có điểm';
                const reasonsChips = (rs.risk_reasons || []).slice(0, 2)
                    .map(reason => `<span class="risk-reason-chip">${escapeHtml(reason)}</span>`)
                    .join('');
                const item = $(`
                    <div class="risk-student-item">
                        <div class="d-flex justify-content-between align-items-center">
                            <span 
                                class="student-detail-link text-dark p-0 border-0" 
                                data-userid="${rs.user_id}" 
                                data-courseid="${courseId}" 
                                title="Click để xem chi tiết"
                            >
                                • ${escapeHtml(rs.fullname)} (${gradeTxt})
                            </span>
                            <span class="risk-badge risk-${escapeHtml(rs.risk_tier)}">${tierLabel}: ${rs.risk_score}</span>
                        </div>
                        <div class="risk-reasons-wrap mt-1">${reasonsChips}</div>
                    </div>
                `);
                riskCard.append(item);
            });
            botMessageContent.append(riskCard);
        }

        // 7. Tài liệu khóa học đề xuất (từ VectorDatabase Hybrid Search)
        const recDocs = progress_data.recommended_docs || [];
        if (recDocs.length > 0) {
            const docsCard = $('<div class="analytics-section-card my-2"></div>');
            docsCard.append('<h6 class="mb-1">Tài liệu liên quan các chủ đề đang yếu:</h6>');
            const ul = $('<ul class="mb-0 pl-3"></ul>');
            recDocs.forEach(doc => {
                const link = $('<a>').attr('href', doc.fileurl)
                    .attr('target', '_blank')
                    .attr('rel', 'noopener noreferrer')
                    .text(doc.filename);
                const li = $('<li class="attachment-item"></li>').text(`Trang ${doc.pagenumber} - `).append(link);
                ul.append(li);
            });
            docsCard.append(ul);
            botMessageContent.append(docsCard);
        }

        const formattedTime = formatTimestamp(getCurrentTime());
        const botTimestamp = $('<div>').addClass('timestamp').text(formattedTime);

        botMessageContent.append(botTimestamp);
        botMessageWrapper.append(botAvatarIcon).append(botMessageContent);
        appendMessage(botMessageWrapper, true);
    }
    /**
     * Nhận diện xem một dòng text thuần có phải là dòng code lập trình hay không
     * @param {string} line
     * @param {number} braceDepth
     * @returns {boolean}
     */
    function isLikelyCodeLine(line, braceDepth) {
        const trimmed = (line || '').trim();
        if (!trimmed) {
            return braceDepth > 0;
        }
        if (braceDepth > 0) {
            return true;
        }
        if (/^(#|\/\/|\/\*|\*\/)/.test(trimmed)) {
            return /^#(?:include|define|ifdef|ifndef|endif|pragma)\b|^\/\/|^\/\*/.test(trimmed);
        }
        if (/^[{}]+;?$/.test(trimmed)) {
            return true;
        }
        if (
            /^(?:using\s+namespace|import\s+|from\s+\S+\s+import|package\s+|public\s+|private\s+|protected\s+|class\s+|struct\s+|enum\s+|template\s*<|typedef\s+|def\s+|async\s+def\s+|function\s+|const\s+|let\s+|var\s+|(?:unsigned\s+|long\s+|short\s+|static\s+|inline\s+|virtual\s+)*(?:int|void|float|double|char|bool|string|auto|size_t)\b|std::|cout\s*<<|cin\s*>>|printf\s*\(|scanf\s*\(|return\b|for\s*\(|while\s*\(|if\s*\(|else\b|switch\s*\(|case\s+.+:|SELECT\s+|INSERT\s+|UPDATE\s+|DELETE\s+)/.test(trimmed)
        ) {
            return true;
        }
        if (/^\s{2,}|\t/.test(line) && /[;{}()=<>]|<<|>>|->|::/.test(trimmed)) {
            return true;
        }
        if (/[{;]$/.test(trimmed) && /[()=<>[\]:]|->|::|\+\+|--|\*=|\+=|-=/.test(trimmed)) {
            return true;
        }
        return false;
    }

    /**
     * Đếm độ chênh lệch dấu ngoặc nhọn { } trên một dòng code
     * @param {string} line
     * @returns {number}
     */
    function countBraceDelta(line) {
        const opens = (line.match(/\{/g) || []).length;
        const closes = (line.match(/\}/g) || []).length;
        return opens - closes;
    }

    /**
     * Format một dòng văn xuôi (escape HTML, giữ inline code `...` và **bold**)
     * @param {string} text
     * @returns {string}
     */
    function formatInlineQuizText(text) {
        let escaped = escapeHtml(text);
        escaped = escaped.replace(/`([^`\n]+)`/g, '<code class="quiz-inline-code">$1</code>');
        escaped = escaped.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
        return escaped;
    }

    /**
     * Render một khối code HTML có thanh tiêu đề ngôn ngữ và nút copy
     * @param {string} codeText
     * @param {string} langLabel
     * @returns {string}
     */
    function renderQuizCodeBlock(codeText, langLabel) {
        const label = (langLabel || 'CODE').toUpperCase();
        const cleanedCode = (codeText || '').replace(/^\n+|\n+$/g, '');
        return `
            <div class="quiz-code-wrapper">
                <div class="quiz-code-header">
                    <span class="quiz-code-lang">${escapeHtml(label)}</span>
                    <button type="button" class="quiz-code-copy-btn" title="Sao chép đoạn mã">
                        <i class="fa-regular fa-copy"></i> Sao chép
                    </button>
                </div>
                <pre class="quiz-code-block"><code>${escapeHtml(cleanedCode)}</code></pre>
            </div>
        `;
    }

    /**
     * Chuyển đổi đoạn text thuần (không bọc backticks) thành HTML tách bạch văn xuôi & code block
     * @param {string} segment
     * @returns {string}
     */
    function renderPlainQuizSegment(segment) {
        if (!segment) {
            return '';
        }
        const lines = segment.split('\n');
        const htmlParts = [];
        let proseBuffer = [];
        let codeBuffer = [];
        let braceDepth = 0;

        const flushProse = function() {
            if (!proseBuffer.length) {
                return;
            }
            const linesHtml = proseBuffer
                .map(line => line.trim())
                .filter(Boolean)
                .map(line => `<p class="quiz-prose-line">${formatInlineQuizText(line)}</p>`);
            if (linesHtml.length) {
                htmlParts.push(linesHtml.join(''));
            }
            proseBuffer = [];
        };

        const flushCode = function() {
            if (!codeBuffer.length) {
                return;
            }
            htmlParts.push(renderQuizCodeBlock(codeBuffer.join('\n'), 'CODE'));
            codeBuffer = [];
            braceDepth = 0;
        };

        for (let i = 0; i < lines.length; i++) {
            const line = lines[i];
            const trimmed = line.trim();

            if (!trimmed && codeBuffer.length > 0 && braceDepth === 0) {
                // Nếu dòng kế tiếp cũng là code thì giữ dòng trống trong cùng code block
                let j = i + 1;
                while (j < lines.length && !lines[j].trim()) {
                    j++;
                }
                if (j < lines.length && isLikelyCodeLine(lines[j], 0)) {
                    codeBuffer.push('');
                    continue;
                }
                flushCode();
                continue;
            }

            if (isLikelyCodeLine(line, braceDepth)) {
                flushProse();
                codeBuffer.push(line);
                braceDepth = Math.max(0, braceDepth + countBraceDelta(line));
            } else {
                flushCode();
                if (trimmed) {
                    proseBuffer.push(line);
                }
            }
        }

        flushCode();
        flushProse();
        return htmlParts.join('');
    }

    /**
     * Định dạng thông minh nội dung câu hỏi/đáp án/giải thích Quiz (hỗ trợ cả fenced & unfenced code + xuống dòng)
     * @param {string} rawText
     * @returns {string}
     */
    function formatQuizRichText(rawText) {
        if (rawText === null || rawText === undefined) {
            return '';
        }
        const normalized = String(rawText).replace(/\r\n?/g, '\n').trim();
        if (!normalized) {
            return '';
        }

        const fenceRegex = /```([a-zA-Z0-9_+#.-]*)\n?([\s\S]*?)```/g;
        const chunks = [];
        let lastIdx = 0;
        let match;

        while ((match = fenceRegex.exec(normalized)) !== null) {
            if (match.index > lastIdx) {
                chunks.push(renderPlainQuizSegment(normalized.slice(lastIdx, match.index)));
            }
            chunks.push(renderQuizCodeBlock(match[2], match[1] || 'CODE'));
            lastIdx = fenceRegex.lastIndex;
        }
        if (lastIdx < normalized.length) {
            chunks.push(renderPlainQuizSegment(normalized.slice(lastIdx)));
        }

        return chunks.join('');
    }

    /**
     * Render chung giao diện Quiz Preview hiện đại cho cả lịch sử tạo quiz và quiz mới tạo
     * @param {Object} opts
     * @param {Array} opts.questions
     * @param {number} opts.requestId
     * @param {boolean} opts.isSaved
     * @param {string} opts.savedCourse
     * @param {number} opts.timeSaved
     * @param {boolean} opts.isHistory
     */
    function renderQuizPreviewCard(opts) {
        const questions = opts.questions || [];
        const requestId = opts.requestId;
        const isSaved = Boolean(opts.isSaved);
        const isHistory = Boolean(opts.isHistory);

        const botMessageWrapper = $('<div>').addClass('bot-message-wrapper');
        const botAvatarIcon = $('<i>').addClass('fa-solid fa-robot mr-2');
        const botMessageContent = $('<div>').addClass('bot-message quiz-preview-bot-message');

        const indexedQuestions = questions.map((q, origIndex) => ({ q, origIndex }));
        const levelGroups = [
            {
                key: 'easy',
                label: 'Dễ • Ghi nhớ',
                badgeClass: 'quiz-level-easy',
                items: indexedQuestions.filter(item => item.q.level === 'easy')
            },
            {
                key: 'medium',
                label: 'Trung bình • Thông hiểu',
                badgeClass: 'quiz-level-medium',
                items: indexedQuestions.filter(item => item.q.level === 'medium')
            },
            {
                key: 'hard',
                label: 'Khó • Vận dụng',
                badgeClass: 'quiz-level-hard',
                items: indexedQuestions.filter(item => item.q.level === 'hard')
            },
            {
                key: 'other',
                label: 'Khác',
                badgeClass: 'quiz-level-other',
                items: indexedQuestions.filter(
                    item => item.q.level !== 'easy' && item.q.level !== 'medium' && item.q.level !== 'hard'
                )
            }
        ];

        const activeGroups = levelGroups.filter(g => g.items.length > 0);
        const titleText = isHistory
            ? `Bộ ${questions.length} câu hỏi`
            : `AI đã soạn xong ${questions.length} câu hỏi!`;

        let subtitleHtml = '';
        if (isSaved) {
            subtitleHtml = `
                <div class="quiz-preview-subtitle is-saved">
                    <i class="fa-solid fa-circle-check"></i>
                    <span>Đã lưu vào <strong>${escapeHtml(opts.savedCourse || '')}</strong> • ${escapeHtml(formatTimestamp(opts.timeSaved))}</span>
                </div>
            `;
        } else {
            const hintText = isHistory
                ? 'Chọn các câu hỏi muốn lưu và nhấn "Lưu" khi đang ở trang khóa học cụ thể:'
                : 'Chọn các câu hỏi muốn lưu vào ngân hàng câu hỏi của khóa học:';
            subtitleHtml = `
                <div class="quiz-preview-subtitle">
                    <span>${hintText}</span>
                    <button type="button" class="quiz-select-all-btn" data-all-selected="true">Bỏ chọn tất cả</button>
                </div>
            `;
        }

        const levelBadgesHtml = activeGroups
            .map(g => `<span class="quiz-summary-chip ${g.badgeClass}">${escapeHtml(g.label.split('•')[0].trim())}: ${g.items.length}</span>`)
            .join('');

        let previewHtml = `
            <div class="quiz-preview-container">
                <div class="quiz-preview-header">
                    <div class="quiz-preview-title-row">
                        <span class="quiz-preview-title">
                            <i class="fa-solid fa-wand-magic-sparkles"></i> ${escapeHtml(titleText)}
                        </span>
                        <div class="quiz-level-badges">${levelBadgesHtml}</div>
                    </div>
                    ${subtitleHtml}
                </div>
                <div class="quiz-preview-list">
        `;

        const optionLetters = ['A', 'B', 'C', 'D'];
        let displayNumber = 0;

        activeGroups.forEach((group) => {
            previewHtml += `
                <div class="quiz-level-header ${group.badgeClass}">
                    <span>${escapeHtml(group.label)}</span>
                    <span class="quiz-level-count">${group.items.length} câu</span>
                </div>
            `;

            group.items.forEach(({ q, origIndex }) => {
                displayNumber++;
                const isChecked = !(isSaved && Number(q.saved) === 0);
                const checkedAttr = isChecked ? 'checked' : '';
                const selectedClass = isChecked ? 'is-selected' : '';
                const disabledAttr = isSaved ? 'disabled' : '';

                let optionsHtml = '';
                (q.options || []).forEach((opt, optIndex) => {
                    const isCorrect = (optIndex === Number(q.correct_answer_index));
                    const letter = optionLetters[optIndex] || String(optIndex + 1);
                    const correctClass = isCorrect ? 'is-correct' : '';
                    const checkIcon = isCorrect
                        ? '<span class="quiz-option-check" title="Đáp án đúng"><i class="fa-solid fa-check"></i></span>'
                        : '';
                    optionsHtml += `
                        <div class="quiz-option-item ${correctClass}">
                            <span class="quiz-option-letter">${letter}</span>
                            <div class="quiz-option-content">${formatQuizRichText(opt)}</div>
                            ${checkIcon}
                        </div>
                    `;
                });

                const explanationHtml = q.explanation
                    ? `
                        <div class="quiz-explanation-box">
                            <div class="quiz-explanation-label">
                                <i class="fa-solid fa-lightbulb"></i> Giải thích
                            </div>
                            <div class="quiz-explanation-content">${formatQuizRichText(q.explanation)}</div>
                        </div>
                    `
                    : '';

                previewHtml += `
                    <div class="quiz-question-card ${selectedClass}">
                        <div class="quiz-question-card-header">
                            <span class="quiz-question-badge">Câu ${displayNumber}</span>
                            <label class="quiz-question-check-label">
                                <input type="checkbox" class="quiz-question-checkbox" ${checkedAttr} ${disabledAttr} data-index="${origIndex}">
                                <span>Chọn câu này</span>
                            </label>
                        </div>
                        <div class="quiz-question-body">
                            ${formatQuizRichText(q.question_text)}
                        </div>
                        <div class="quiz-options-list">
                            ${optionsHtml}
                        </div>
                        ${explanationHtml}
                    </div>
                `;
            });
        });

        previewHtml += `</div>`;

        if (isSaved) {
            const savedCount = questions.filter(q => Number(q.saved) === 1).length;
            previewHtml += `
                <button class="btn btn-secondary btn-sm w-100 mt-2 btn-save-quiz-to-moodle" disabled>
                    <i class="fa-solid fa-circle-check"></i> Đã lưu ${savedCount}/${questions.length} câu hỏi
                </button>
            `;
        } else {
            previewHtml += `
                <button class="btn btn-success btn-sm w-100 mt-2 btn-save-quiz-to-moodle">
                    <i class="fa-solid fa-floppy-disk"></i> Lưu <span class="selected-count">${questions.length}</span> câu hỏi đã chọn
                </button>
            `;
        }

        previewHtml += `</div>`;

        botMessageContent.html(previewHtml);
        botMessageWrapper.append(botAvatarIcon).append(botMessageContent);
        appendMessage(botMessageWrapper, true);

        // Sao chép đoạn mã trong thẻ câu hỏi
        botMessageContent.find('.quiz-code-copy-btn').off('click').on('click', function(e) {
            e.preventDefault();
            e.stopPropagation();
            const btn = $(this);
            const codeText = btn.closest('.quiz-code-wrapper').find('code').text();
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(codeText).then(() => {
                    btn.html('<i class="fa-solid fa-check"></i> Đã chép');
                    setTimeout(() => {
                        btn.html('<i class="fa-regular fa-copy"></i> Sao chép');
                    }, 1500);
                });
            }
        });

        if (isSaved) {
            return;
        }

        const saveBtn = botMessageContent.find('.btn-save-quiz-to-moodle');
        const checkboxes = botMessageContent.find('.quiz-question-checkbox');
        const countDisplay = saveBtn.find('.selected-count');
        const selectAllBtn = botMessageContent.find('.quiz-select-all-btn');

        const syncSelectionUi = function() {
            const checkedCount = checkboxes.filter(':checked').length;
            countDisplay.text(checkedCount);

            checkboxes.each(function() {
                $(this).closest('.quiz-question-card').toggleClass('is-selected', $(this).is(':checked'));
            });

            const allSelected = checkedCount === checkboxes.length && checkboxes.length > 0;
            selectAllBtn
                .attr('data-all-selected', allSelected ? 'true' : 'false')
                .text(allSelected ? 'Bỏ chọn tất cả' : 'Chọn tất cả');

            if (checkedCount > 0) {
                saveBtn.prop('disabled', false).removeClass('btn-secondary').addClass('btn-success');
            } else {
                saveBtn.prop('disabled', true).removeClass('btn-success').addClass('btn-secondary');
            }
        };

        checkboxes.off('change').on('change', syncSelectionUi);

        selectAllBtn.off('click').on('click', function(e) {
            e.preventDefault();
            const shouldSelectAll = $(this).attr('data-all-selected') !== 'true';
            checkboxes.prop('checked', shouldSelectAll);
            syncSelectionUi();
        });

        saveBtn.off('click').on('click', function() {
            const selectedQuestions = [];
            checkboxes.filter(':checked').each(function() {
                const origIdx = Number($(this).attr('data-index'));
                if (!Number.isNaN(origIdx) && questions[origIdx]) {
                    selectedQuestions.push(questions[origIdx]);
                }
            });
            executeSaveQuizAction(selectedQuestions, requestId, saveBtn, checkboxes);
        });
    }

    /**
     * Hiên thị lại tất cả các yêu cầu tạo quiz đã có trong lịch sử
     * Yêu cầu nào có saved = 0, thì cho phép người dùng chọn câu hỏi và nhấn saveBtn để lưu vào ngân hàng câu hỏi
     * Yêu cầu nào có saved = 1 thì hiển thị dưới dạng đã được lưu (disabled checkbox và nút saveBtn)
     * @param {Array} req_history_data - Dữ liệu lịch sử yêu cầu tạo quiz
     */
    function showQuizGenRequestHistory(req_history_data) {
        for (let i = 0; i < req_history_data.length; i++) {
            let current_req = req_history_data[i];

            showUserMessage(current_req.userrequest, current_req.timecreated, true);

            renderQuizPreviewCard({
                questions: current_req.questions || [],
                requestId: current_req.request_id,
                isSaved: Number(current_req.saved) === 1,
                savedCourse: current_req.saved_in_course,
                timeSaved: current_req.timesaved,
                isHistory: true
            });
        }
    }
    /**
     * Bật chế độ tạo quiz
     */
    function handleCreateQuizClick() {
        cancelPendingConversationSwitch();
        // Dọn dẹp chat window và reset state
        chatWindow.empty();
        currentConversationId = 0;
        sidebarContent.find('.sidebar-item').removeClass('active');

        // Ẩn menu hành động
        chatActionsMenu.addClass('d-none');
        inputMode = 'quiz'; // Chuyển sang trạng thái tạo quiz

        // Gọi ajax để regen các quiz gen request cũ
        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa fa-robot"></i>
            </div>
        `);
        appendMessage(loadingEffect, true);

        ajax.call([{
            methodname: 'local_mychatbot_get_quiz_gen_history',
            args: {},
            done: function(data) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');

                if (data && data.length > 0) {
                    showQuizGenRequestHistory(data);
                } else {
                    showSystemMessage("Bạn chưa có yêu cầu tạo quiz nào.", "info");
                }
            },
            fail: function(ex) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
                showSystemMessage(`Lỗi khi lấy lịch sử các yêu cầu tạo quiz: (${ex.message})`, "status-error");
            }
        }]);

        // Hiển thị Form Tạo Quiz
        $('#quiz-options-container').removeClass('d-none');

        // Đổi placeholder của ô nhập liệu để điều hướng người dùng
        chatInput.attr('placeholder', 'Nhập chủ đề Quiz...');
        chatInput.focus();
    }

    /**
     * Hiển thị lỗi nếu người dùng không nhập tin nhắn khi đang ở chế độ chat
     */
    function showChatInputError() {
        $('#input-error span').text('Vui lòng không bỏ trống tin nhắn.'); // Cập nhật nội dung lỗi
        $('#input-error').removeClass('d-none');
    }

    /**
     * Ẩn lỗi ô nhập liệu trong chế độ chat
     */
    function hideChatInputError() {
        $('#input-error span').text(''); // Xóa nội dung lỗi
        $('#input-error').addClass('d-none');
    }

    /**
     * Hiển thị lỗi nếu người dùng không nhập yêu cầu tạo quiz (prompt) khi đang ở chế độ tạo quiz
     */
    function showQuizPromptError() {
        $('#input-error span').text('Vui lòng nhập chủ đề Quiz.'); // Cập nhật nội dung lỗi
        $('#input-error').removeClass('d-none');
    }

    /**
     * Ẩn lỗi liên quan đến tạo quiz (lỗi không nhập prompt)
     */
    function hideQuizPromptError() {
        $('#input-error span').text(''); // Xóa nội dung lỗi
        $('#input-error').addClass('d-none');
    }

    /**
     * Hiển thị lỗi nếu người dùng không chọn số lượng câu hỏi ở bất kỳ độ khó nào khi đang ở chế độ tạo quiz
     */
    function showQuizDifficultyError() {
        $('#quiz-difficulty-error span').text('Vui lòng chọn số lượng câu hỏi ở ít nhất 1 độ khó.'); // Cập nhật nội dung lỗi
        $('#quiz-difficulty-error').removeClass('d-none');
    }

    /**
     * Ẩn lỗi liên quan đến tạo quiz (lỗi không chọn số lượng ở bất kì độ khó nào)
     */
    function hideQuizDifficultyError() {
        $('#quiz-difficulty-error span').text(''); // Xóa nội dung lỗi
        $('#quiz-difficulty-error').addClass('d-none');
    }

    /**
     * Lưu trữ và kiểm tra file PDF được chọn để tạo Quiz
     * @param {File|null} file
     * @returns {boolean}
     */
    function setSelectedQuizFile(file) {
        if (!file) {
            selectedQuizFile = null;
            $('#quiz-selected-file').addClass('d-none');
            return false;
        }
        const fileName = (file.name || '').toLowerCase();
        const isPdfMime = file.type === 'application/pdf';
        if (!fileName.endsWith('.pdf') && !isPdfMime) {
            notification.addNotification({
                message: 'Chỉ hỗ trợ tải lên tài liệu định dạng .pdf.',
                type: 'error'
            });
            selectedQuizFile = null;
            $('#quiz-ai-file').val('');
            $('#quiz-selected-file').addClass('d-none');
            return false;
        }
        if (file.size > MAX_QUIZ_FILE_BYTES) {
            notification.addNotification({
                message: 'Kích thước file vượt quá giới hạn tối đa 10MB.',
                type: 'error'
            });
            selectedQuizFile = null;
            $('#quiz-ai-file').val('');
            $('#quiz-selected-file').addClass('d-none');
            return false;
        }
        selectedQuizFile = file;
        $('#quiz-file-name').text(file.name);
        $('#quiz-selected-file').removeClass('d-none');
        hideQuizPromptError();
        return true;
    }

    /**
     * Kiểm tra đã có file PDF được chọn hợp lệ hay chưa
     * @returns {File|null}
     */
    function getSelectedQuizFile() {
        const fileInput = $('#quiz-ai-file')[0];
        if (selectedQuizFile) {
            return selectedQuizFile;
        }
        if (fileInput && fileInput.files && fileInput.files.length > 0) {
            return fileInput.files[0];
        }
        return null;
    }

    /**
     * Kiểm tra xem người dùng đã chọn số lượng câu hỏi ở ít nhất 1 độ khó chưa khi đang ở chế độ tạo quiz
     */
    function validateQuizRequestData() {
        // Yêu cầu phải có chủ đề quiz hoặc tài liệu PDF đính kèm
        let prompt = chatInput.val().trim();
        let hasFile = Boolean(getSelectedQuizFile());
        if (!prompt && !hasFile) {
            showQuizPromptError();
            return false;
        }

        // Kiểm tra số lượng câu hỏi ở mỗi độ khó, nếu người dùng để trống thì mặc định là 0
        let num_easy = parseInt($('#quiz-ai-easy').val()) || 0;
        let num_medium = parseInt($('#quiz-ai-medium').val()) || 0;
        let num_hard = parseInt($('#quiz-ai-hard').val()) || 0;

        const total = num_easy + num_medium + num_hard;

        if (total <= 0) {
            showQuizDifficultyError();
            return false;
        }

        hideQuizPromptError();
        hideQuizDifficultyError();
        return true;
    }
    /**
     * Tắt chế độ tạo Quiz, trở về Chat bình thường
     */
    function closeQuizMode() {
        inputMode = 'chat'; // Trả về trạng thái Chat
        selectedQuizFile = null;

        // chatWindow.find('.system-message.info').filter(function() {
        //     return $(this).text().includes("Bạn chưa có yêu cầu tạo quiz nào.");
        // }).remove();
        deleteSystemMessages();

        hideQuizPromptError();
        hideQuizDifficultyError();

        $('#quiz-options-container').addClass('d-none');
        $('#quiz-ai-file').val(''); // Xóa file đã chọn (nếu có)
        $('#quiz-selected-file').addClass('d-none');

        // Reset lại ô nhập liệu
        chatInput.val('');
        chatInput.attr('placeholder', 'Nhập tin nhắn...');
        autoGrowTextarea(chatInput[0], true);
    }
    /**
     * Hiển thị tên file được upload
     */
    function displayUploadedFileName() {
        let quizFileInput = $('#quiz-ai-file')[0];
        let file = (quizFileInput && quizFileInput.files && quizFileInput.files[0]) || null;
        setSelectedQuizFile(file);
    }

    /**
     * Xóa file đã upload
     */
    function removeFileUpload() {
        selectedQuizFile = null;
        $('#quiz-ai-file').val(''); // Reset file input
        $('#quiz-selected-file').addClass('d-none');
    }

    /**
     * update giá trị tổng số câu trên giao diện khi thay đổi số lượng câu hỏi ở bất kỳ độ khó nào
     */
    function updateTotal() {
        hideQuizPromptError(); // Ẩn lỗi ô nhập liệu nếu có
        hideQuizDifficultyError(); // Ẩn lỗi quiz nếu có

        const total = $('#quiz-total-count');

        const totalValue = (parseInt($('#quiz-ai-easy').val()) || 0) +
            (parseInt($('#quiz-ai-medium').val()) || 0) +
            (parseInt($('#quiz-ai-hard').val()) || 0);

        total.text(`Tổng: ${totalValue} câu`);
    }
    /**
     * Xử lý dữ liệu form và đọc file thành Base64 trước khi gọi API
     */
    function processQuizGenerationRequest() {
        let prompt = chatInput.val().trim(); // LẤY TRỰC TIẾP TỪ Ô NHẬP LIỆU CHÍNH
        // QUAN TRỌNG: Lấy đối tượng File TRƯỚC khi closeQuizMode() reset input file
        let file = getSelectedQuizFile();
        let num_easy = parseInt($('#quiz-ai-easy').val()) || 0;
        let num_medium = parseInt($('#quiz-ai-medium').val()) || 0;
        let num_hard = parseInt($('#quiz-ai-hard').val()) || 0;
        let userMsgText = `Yêu cầu tạo ${num_easy + num_medium + num_hard} câu hỏi.<br>`;

        let requestData = {
            prompt: prompt,
            num_easy: num_easy,
            num_medium: num_medium,
            num_hard: num_hard,
            filename: '',
            filedata: '', // Dành cho chuỗi Base64
            userrequest: ''
        };

        // Đóng form giao diện ngay khi bắt đầu xử lý để người dùng thấy chat window
        closeQuizMode();

        // Nếu có file, dùng FileReader để mã hóa thành Base64
        if (file) {
            requestData.filename = file.name;
            userMsgText += `Dựa trên tài liệu: <strong>${escapeHtml(requestData.filename)}</strong>`;
            if (requestData.prompt) {
                userMsgText += `<br>Chủ đề: <strong>${escapeHtml(requestData.prompt)}</strong>`;
            }
            requestData.userrequest = userMsgText;

            let reader = new FileReader();
            reader.onload = function(e) {
                // e.target.result có dạng "data:application/pdf;base64,JVBERi0xLjQK..."
                // Ta chỉ lấy phần nội dung đằng sau dấu phẩy
                let resultStr = e.target.result || '';
                let base64String = resultStr.includes(',') ? resultStr.split(',')[1] : resultStr;
                requestData.filedata = base64String;
                sendQuizGenerationAjax(requestData);
            };
            reader.onerror = function() {
                notification.addNotification({ message: 'Lỗi khi đọc tài liệu tải lên.', type: 'error' });
            };
            // Đọc file dưới dạng URL Data (chứa Base64)
            reader.readAsDataURL(file);
        } else {
            userMsgText += `Chủ đề: <strong>${escapeHtml(requestData.prompt)}</strong>`;
            requestData.userrequest = userMsgText;
            // Nếu không có file, gửi đi luôn
            sendQuizGenerationAjax(requestData);
        }
    }
    /**
     * Hàm này sẽ được gọi sau khi đã có dữ liệu sẵn sàng (đọc file thành Base64 nếu có) để gửi yêu cầu tạo quiz lên backend
     * @param {Object} requestData - Dữ liệu đã được chuẩn bị sẵn sàng để gửi lên backend
     */
    function sendQuizGenerationAjax(requestData) {
        // Hiển thị một tin nhắn giả lập người dùng yêu cầu AI
        showUserMessage(requestData.userrequest, getCurrentTime(), true);

        // Hiệu ứng Loading
        chatbotContainer.removeClass('no-before no-after');
        const loadingEffect = $('<div>').addClass('pulse-container bot-loading');
        loadingEffect.html(`
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="pulse-ring"></div>
            <div class="core-circle">
                <i class="fa-solid fa-wand-magic-sparkles text-warning">
                </i>
            </div>
        `);
        appendMessage(loadingEffect, true);

        // Gọi Web Service
        ajax.call([{
            methodname: 'local_mychatbot_generate_quiz',
            args: requestData,
            done: function(data) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');

                if (data && data.questions && data.questions.length > 0 && data.request_id) {
                    showQuizPreview(data.questions, data.request_id);
                }
                else {
                    showSystemMessage("Không nhận được dữ liệu câu hỏi từ chatbot.", "info");
                }
            },
            fail: function(ex) {
                loadingEffect.remove();
                chatbotContainer.addClass('no-before no-after');
                notification.exception(ex);
                showSystemMessage(`Lỗi gọi API: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Hiển thị bản Xem trước (Preview) các câu hỏi và nút "Lưu vào khóa học"
     * @param {Array} questions - Danh sách câu hỏi đã được AI tạo ra, mỗi câu hỏi có thể có cấu trúc như sau:
     * {
     *   "question_text": "Câu hỏi 1",
     *   "options": ["Đáp án 1", "Đáp án 2", "Đáp án 3", "Đáp án 4"],
     *   "correct_answer_index": 0,
     *   "explanation": "Giải thích cho câu hỏi 1"
     * }
     * @param {number} request_id - ID của yêu cầu tạo quiz nhằm mục đích tracking sau này
     */
    function showQuizPreview(questions, request_id) {
        if (!questions || questions.length === 0) {
            showSystemMessage("AI không tạo được câu hỏi nào từ nội dung này.", "warning");
            return;
        }

        renderQuizPreviewCard({
            questions: questions,
            requestId: request_id,
            isSaved: false,
            savedCourse: '',
            timeSaved: 0,
            isHistory: false
        });
    }
    /**
     * Hàm thực hiện gọi AJAX để lưu danh sách câu hỏi đã lọc
     * @param {Array} selectedQuestions - Mảng các câu hỏi đã được người dùng chọn để lưu
     * @param {number} request_id - ID của yêu cầu tạo quiz nhằm mục đích tracking để cập nhật cột saved của yêu cầu đó trong db
     * @param {Object} saveBtn - Đối tượng jQuery của nút "Lưu vào ngân hàng câu hỏi"
     * @param {Object} checkboxes - Đối tượng jQuery của các checkbox câu hỏi, dùng để vô hiệu hóa sau khi lưu thành công
     */
    function executeSaveQuizAction(selectedQuestions, request_id, saveBtn, checkboxes) {
        let courseId = getCurrentCourseId();

        if (!courseId || courseId <= 1) {
            notification.addNotification({
                message: 'Không tìm thấy ID khóa học. Vui lòng mở chatbot tại trang một khóa học cụ thể.',
                type: 'error'
            });
            return;
        }

        saveBtn.prop('disabled', true).html('<i class="fa fa-spinner fa-spin"></i> Đang lưu...');

        ajax.call([{
            methodname: 'local_mychatbot_save_quiz_questions',
            args: {
                courseid: courseId,
                request_id: request_id,
                questionsjson: JSON.stringify(selectedQuestions) // Chỉ gửi những câu đã chọn
            },
            done: function(data) {
                if (data.status === 'success') {
                    saveBtn.removeClass('btn-success').addClass('btn-secondary')
                           .html('<i class="fa fa-check"></i> Hoàn tất');
                    // Vô hiệu hóa checkbox sau khi lưu thành công
                    checkboxes.prop('disabled', true);
                    showSystemMessage(data.message, "status-ok");
                    notification.addNotification({ message: data.message, type: 'success' });
                } else {
                    saveBtn.prop('disabled', false).html('<i class="fa fa-save"></i> Thử lại');
                    showSystemMessage(data.message, "status-error");
                }
            },
            fail: function(ex) {
                saveBtn.prop('disabled', false).html('<i class="fa fa-save"></i> Thử lại');
                notification.exception(ex);
                showSystemMessage(`Lỗi khi lưu câu hỏi: (${ex.message})`, "status-error");
            }
        }]);
    }
    /**
     * Kiểm tra khung nhìn hiện tại có phải mobile (< 768px) hay không
     * @returns {boolean}
     */
    function isMobileViewport() {
        return (window.innerWidth || 0) < 768;
    }

    /**
     * Trả về chiều rộng sidebar tương ứng với breakpoint desktop/tablet hiện tại
     * @returns {number}
     */
    function getDesktopSidebarWidth() {
        var vw = window.innerWidth || 0;
        if (vw < 768) {
            return 0;
        }
        return vw >= 1200 ? 245 : 220;
    }

    /**
     * Kiểm tra sidebar lịch sử đang mở hay đóng
     * @returns {boolean}
     */
    function isSidebarOpen() {
        return Boolean(chatbotContainer && chatbotContainer.hasClass('sidebar-expanded'));
    }

    /**
     * Kẹp kích thước khung chat trong phạm vi an toàn của viewport hiện tại
     * @param {number|null} mainWidth - Chiều rộng vùng chat chính (không tính sidebar)
     * @param {number|null} height - Chiều cao tổng của khung chat
     * @param {boolean} sidebarOpen - Trạng thái mở của sidebar
     * @returns {{mainWidth: number|null, height: number|null, totalWidth: number|null}}
     */
    function clampPanelSize(mainWidth, height, sidebarOpen) {
        var vw = window.innerWidth || 1280;
        var vh = window.innerHeight || 800;
        var sidebarW = sidebarOpen ? getDesktopSidebarWidth() : 0;
        var maxTotalW = Math.max(MIN_MAIN_WIDTH + sidebarW, vw - VIEWPORT_SAFE_MARGIN);
        var maxMainW = Math.max(MIN_MAIN_WIDTH, maxTotalW - sidebarW);
        var maxH = Math.max(MIN_PANEL_HEIGHT, vh - VIEWPORT_SAFE_MARGIN);

        var clampedMainW = null;
        if (typeof mainWidth === 'number' && !isNaN(mainWidth) && isFinite(mainWidth)) {
            clampedMainW = Math.round(Math.min(Math.max(mainWidth, MIN_MAIN_WIDTH), maxMainW));
        }

        var clampedH = null;
        if (typeof height === 'number' && !isNaN(height) && isFinite(height)) {
            clampedH = Math.round(Math.min(Math.max(height, MIN_PANEL_HEIGHT), maxH));
        }

        return {
            mainWidth: clampedMainW,
            height: clampedH,
            totalWidth: clampedMainW !== null ? clampedMainW + sidebarW : null
        };
    }

    /**
     * Đọc kích thước ưa thích đã lưu từ localStorage
     * @returns {{mainWidth: number|null, height: number|null}|null}
     */
    function loadSavedPanelSize() {
        try {
            if (!window.localStorage) {
                return null;
            }
            var raw = window.localStorage.getItem(PANEL_SIZE_STORAGE_KEY);
            if (!raw) {
                return null;
            }
            var parsed = JSON.parse(raw);
            if (!parsed || typeof parsed !== 'object') {
                return null;
            }
            var mainW = typeof parsed.mainWidth === 'number' && isFinite(parsed.mainWidth) ? parsed.mainWidth : null;
            var h = typeof parsed.height === 'number' && isFinite(parsed.height) ? parsed.height : null;
            if (mainW === null && h === null) {
                return null;
            }
            return { mainWidth: mainW, height: h };
        } catch (e) {
            return null;
        }
    }

    /**
     * Lưu (hoặc xóa) kích thước ưa thích vào localStorage
     * @param {{mainWidth: number|null, height: number|null}|null} sizeObj
     */
    function savePanelSize(sizeObj) {
        try {
            if (!window.localStorage) {
                return;
            }
            if (!sizeObj || (sizeObj.mainWidth === null && sizeObj.height === null)) {
                window.localStorage.removeItem(PANEL_SIZE_STORAGE_KEY);
                return;
            }
            window.localStorage.setItem(PANEL_SIZE_STORAGE_KEY, JSON.stringify({
                mainWidth: sizeObj.mainWidth,
                height: sizeObj.height
            }));
        } catch (e) {
            // Bỏ qua nếu trình duyệt chặn localStorage (chế độ ẩn danh / quota)
        }
    }

    /**
     * Cập nhật icon & nhãn của nút phóng to/thu gọn nhanh trên header
     */
    function updateExpandButtonUI() {
        if (!expandButton || !expandButton.length) {
            return;
        }
        var icon = expandButton.find('i');
        if (isPanelExpanded) {
            if (icon.length) {
                icon.removeClass('fa-expand').addClass('fa-compress');
            }
            expandButton.attr('title', 'Thu gọn khung chat').attr('aria-label', 'Thu gọn khung chat');
        } else {
            if (icon.length) {
                icon.removeClass('fa-compress').addClass('fa-expand');
            }
            expandButton.attr('title', 'Phóng to khung chat').attr('aria-label', 'Phóng to khung chat');
        }
    }

    /**
     * Áp dụng kích thước lên #chatbot-container (tự bỏ inline size trên mobile hoặc khi về mặc định)
     * @param {{mainWidth: number|null, height: number|null}|null} sizeObj
     */
    function applyPanelSize(sizeObj) {
        if (!chatbotContainer || !chatbotContainer.length) {
            return;
        }
        var el = chatbotContainer[0];
        if (!el || !el.style) {
            return;
        }
        if (isMobileViewport() || !sizeObj || (sizeObj.mainWidth === null && sizeObj.height === null)) {
            el.style.removeProperty('width');
            el.style.removeProperty('height');
            return;
        }
        var clamped = clampPanelSize(sizeObj.mainWidth, sizeObj.height, isSidebarOpen());
        if (clamped.totalWidth !== null) {
            el.style.width = clamped.totalWidth + 'px';
        } else {
            el.style.removeProperty('width');
        }
        if (clamped.height !== null) {
            el.style.height = clamped.height + 'px';
        } else {
            el.style.removeProperty('height');
        }
    }

    /**
     * Tính kích thước tối ưu cho chế độ phóng to nhanh
     * @returns {{mainWidth: number, height: number}}
     */
    function getExpandedPanelSize() {
        var vw = window.innerWidth || 1280;
        var vh = window.innerHeight || 800;
        var sidebarW = isSidebarOpen() ? getDesktopSidebarWidth() : 0;
        var targetTotalW = Math.min(Math.round(vw * 0.9), 1120, vw - VIEWPORT_SAFE_MARGIN);
        var targetMainW = Math.max(MIN_MAIN_WIDTH, targetTotalW - sidebarW);
        var targetH = Math.min(Math.round(vh * 0.9), 860, vh - VIEWPORT_SAFE_MARGIN);
        return { mainWidth: targetMainW, height: targetH };
    }

    /**
     * Đồng bộ kích thước khung chat theo trạng thái hiện tại (phóng to / tùy chỉnh / mặc định / mobile)
     */
    function syncPanelSizeForCurrentState() {
        if (isMobileViewport()) {
            applyPanelSize(null);
            return;
        }
        if (isPanelExpanded) {
            applyPanelSize(getExpandedPanelSize());
        } else if (customPanelSize) {
            applyPanelSize(customPanelSize);
        } else {
            applyPanelSize(null);
        }
    }

    /**
     * Đặt lại kích thước khung chat về mặc định responsive (hiệu ứng trượt mượt)
     */
    function resetPanelSizeToDefault() {
        isPanelExpanded = false;
        preExpandPanelSize = null;
        customPanelSize = null;
        savePanelSize(null);
        updateExpandButtonUI();
        applyPanelSize(null);
    }

    /**
     * Chuyển đổi nhanh giữa chế độ phóng to và kích thước trước đó
     */
    function toggleExpandPanel() {
        if (isMobileViewport()) {
            return;
        }
        if (isPanelExpanded) {
            isPanelExpanded = false;
            customPanelSize = preExpandPanelSize
                ? { mainWidth: preExpandPanelSize.mainWidth, height: preExpandPanelSize.height }
                : null;
            preExpandPanelSize = null;
            updateExpandButtonUI();
            applyPanelSize(customPanelSize);
        } else {
            preExpandPanelSize = customPanelSize
                ? { mainWidth: customPanelSize.mainWidth, height: customPanelSize.height }
                : null;
            isPanelExpanded = true;
            updateExpandButtonUI();
            applyPanelSize(getExpandedPanelSize());
        }
    }

    /**
     * Đảm bảo 3 tay cầm kéo thả tồn tại trong #chatbot-container (phòng trường hợp lib.php chưa cập nhật kịp)
     */
    function ensureResizeHandles() {
        if (!chatbotContainer || !chatbotContainer.length) {
            return;
        }
        if (chatbotContainer.find('.chatbot-resize-handle').length === 0) {
            chatbotContainer.prepend(
                '<div class="chatbot-resize-handle chatbot-resize-left" data-resize="left" role="separator" aria-orientation="vertical" aria-label="Kéo để thay đổi chiều rộng" title="Kéo để thay đổi chiều rộng (nhấp đúp để đặt lại)"></div>' +
                '<div class="chatbot-resize-handle chatbot-resize-top" data-resize="top" role="separator" aria-orientation="horizontal" aria-label="Kéo để thay đổi chiều cao" title="Kéo để thay đổi chiều cao (nhấp đúp để đặt lại)"></div>' +
                '<div class="chatbot-resize-handle chatbot-resize-top-left" data-resize="top-left" aria-label="Kéo để co dãn kích thước" title="Kéo để co dãn kích thước (nhấp đúp để đặt lại)"></div>'
            );
        }
    }

    /**
     * Khởi tạo tính năng kéo thả co dãn 60fps bằng Pointer Events + requestAnimationFrame
     */
    function initResizablePanel() {
        if (!chatbotContainer || !chatbotContainer.length) {
            return;
        }
        ensureResizeHandles();
        customPanelSize = loadSavedPanelSize();
        updateExpandButtonUI();
        syncPanelSizeForCurrentState();

        var containerEl = chatbotContainer[0];
        var rootEl = document.documentElement;
        var cursorClassByDir = {
            'left': 'cb-resizing-ew',
            'top': 'cb-resizing-ns',
            'top-left': 'cb-resizing-nwse'
        };

        var handles = containerEl && containerEl.querySelectorAll
            ? containerEl.querySelectorAll('.chatbot-resize-handle')
            : [];

        Array.prototype.forEach.call(handles, function(handleEl) {
            if (handleEl.getAttribute('data-resize-bound') === '1') {
                return;
            }
            handleEl.setAttribute('data-resize-bound', '1');

            var dragState = null;

            var computeAndApplyFrame = function() {
                if (!dragState) {
                    return;
                }
                dragState.rafId = null;
                var dir = dragState.dir;
                var resizeW = dir === 'left' || dir === 'top-left';
                var resizeH = dir === 'top' || dir === 'top-left';

                var rawMainW = dragState.baseMainWidth;
                if (resizeW) {
                    var nextTotalW = dragState.startWidth + (dragState.startX - dragState.pendingX);
                    rawMainW = nextTotalW - dragState.sidebarW;
                }

                var rawH = dragState.baseHeight;
                if (resizeH) {
                    rawH = dragState.startHeight + (dragState.startY - dragState.pendingY);
                }

                var clamped = clampPanelSize(rawMainW, rawH, dragState.sidebarOpen);
                if (resizeW && clamped.totalWidth !== null) {
                    containerEl.style.width = clamped.totalWidth + 'px';
                }
                if (resizeH && clamped.height !== null) {
                    containerEl.style.height = clamped.height + 'px';
                }
                dragState.latestSize = {
                    mainWidth: clamped.mainWidth,
                    height: clamped.height
                };
            };

            var finishDrag = function(e, cancelled) {
                if (!dragState) {
                    return;
                }
                if (dragState.rafId !== null && window.cancelAnimationFrame) {
                    window.cancelAnimationFrame(dragState.rafId);
                    dragState.rafId = null;
                }
                if (!cancelled && dragState.hasMoved) {
                    computeAndApplyFrame();
                }

                try {
                    if (handleEl.releasePointerCapture && e && typeof e.pointerId === 'number') {
                        handleEl.releasePointerCapture(e.pointerId);
                    }
                } catch (err) {
                    // Bỏ qua nếu pointer capture đã được giải phóng
                }

                chatbotContainer.removeClass('is-resizing');
                handleEl.classList.remove('is-active');
                if (rootEl && rootEl.classList) {
                    rootEl.classList.remove('cb-resizing-active', 'cb-resizing-ew', 'cb-resizing-ns', 'cb-resizing-nwse');
                }

                var committed = !cancelled && dragState.hasMoved && dragState.latestSize
                    ? dragState.latestSize
                    : null;
                dragState = null;

                if (committed) {
                    isPanelExpanded = false;
                    preExpandPanelSize = null;
                    updateExpandButtonUI();
                    customPanelSize = committed;
                    savePanelSize(customPanelSize);
                }
            };

            handleEl.addEventListener('pointerdown', function(e) {
                if (isMobileViewport()) {
                    return;
                }
                if (e.pointerType === 'mouse' && e.button !== 0) {
                    return;
                }
                e.preventDefault();
                e.stopPropagation();

                var rect = containerEl.getBoundingClientRect();
                var sidebarOpen = isSidebarOpen();
                var sidebarW = sidebarOpen ? getDesktopSidebarWidth() : 0;
                var dir = handleEl.getAttribute('data-resize') || 'top-left';

                // Bảo toàn trục còn lại nếu đang ở chế độ phóng to rồi kéo 1 cạnh đơn
                var baseMainWidth = isPanelExpanded
                    ? Math.max(MIN_MAIN_WIDTH, rect.width - sidebarW)
                    : (customPanelSize ? customPanelSize.mainWidth : null);
                var baseHeight = isPanelExpanded
                    ? rect.height
                    : (customPanelSize ? customPanelSize.height : null);

                dragState = {
                    pointerId: e.pointerId,
                    dir: dir,
                    startX: e.clientX,
                    startY: e.clientY,
                    pendingX: e.clientX,
                    pendingY: e.clientY,
                    startWidth: rect.width,
                    startHeight: rect.height,
                    sidebarOpen: sidebarOpen,
                    sidebarW: sidebarW,
                    baseMainWidth: baseMainWidth,
                    baseHeight: baseHeight,
                    rafId: null,
                    hasMoved: false,
                    latestSize: null
                };

                chatbotContainer.addClass('is-resizing');
                handleEl.classList.add('is-active');
                if (rootEl && rootEl.classList) {
                    rootEl.classList.add('cb-resizing-active', cursorClassByDir[dir] || 'cb-resizing-nwse');
                }
                try {
                    if (handleEl.setPointerCapture && typeof e.pointerId === 'number') {
                        handleEl.setPointerCapture(e.pointerId);
                    }
                } catch (err) {
                    // Fallback an toàn nếu môi trường không hỗ trợ pointer capture
                }
            });

            handleEl.addEventListener('pointermove', function(e) {
                if (!dragState || (typeof e.pointerId === 'number' && e.pointerId !== dragState.pointerId)) {
                    return;
                }
                dragState.pendingX = e.clientX;
                dragState.pendingY = e.clientY;
                if (
                    Math.abs(dragState.pendingX - dragState.startX) >= 2 ||
                    Math.abs(dragState.pendingY - dragState.startY) >= 2
                ) {
                    dragState.hasMoved = true;
                }
                if (dragState.rafId === null) {
                    dragState.rafId = window.requestAnimationFrame(computeAndApplyFrame);
                }
            });

            handleEl.addEventListener('pointerup', function(e) {
                finishDrag(e, false);
            });

            handleEl.addEventListener('pointercancel', function(e) {
                finishDrag(e, true);
            });

            handleEl.addEventListener('dblclick', function(e) {
                if (isMobileViewport()) {
                    return;
                }
                e.preventDefault();
                e.stopPropagation();
                resetPanelSizeToDefault();
            });
        });

        if (expandButton && expandButton.length) {
            expandButton.off('click.mychatbotExpand').on('click.mychatbotExpand', function(e) {
                e.preventDefault();
                e.stopPropagation();
                toggleExpandPanel();
            });
        }

        // Tự động kẹp kích thước khi cửa sổ trình duyệt thay đổi kích cỡ
        var windowResizeRaf = null;
        $(window).off('resize.mychatbotResize').on('resize.mychatbotResize', function() {
            if (windowResizeRaf !== null) {
                return;
            }
            windowResizeRaf = window.requestAnimationFrame(function() {
                windowResizeRaf = null;
                syncPanelSizeForCurrentState();
            });
        });
    }

    /**
     * Đọc theme đã lưu của người dùng từ localStorage (mặc định 'light')
     * @returns {string} 'light' | 'dark'
     */
    function loadSavedTheme() {
        try {
            if (!window.localStorage) {
                return 'light';
            }
            var saved = window.localStorage.getItem(THEME_STORAGE_KEY);
            return saved === 'dark' ? 'dark' : 'light';
        } catch (e) {
            return 'light';
        }
    }

    /**
     * Lưu lựa chọn theme của người dùng vào localStorage
     * @param {string} theme - 'light' | 'dark'
     */
    function saveThemePreference(theme) {
        try {
            if (!window.localStorage) {
                return;
            }
            window.localStorage.setItem(THEME_STORAGE_KEY, theme === 'dark' ? 'dark' : 'light');
        } catch (e) {
            // Bỏ qua nếu trình duyệt chặn localStorage (chế độ ẩn danh / quota)
        }
    }

    /**
     * Đồng bộ icon, tooltip và thuộc tính ARIA cho nút chuyển đổi theme trên header
     * @param {string} theme - 'light' | 'dark'
     */
    function updateThemeToggleUI(theme) {
        if (!themeToggleBtn || !themeToggleBtn.length) {
            return;
        }
        var isDark = theme === 'dark';
        var icon = themeToggleBtn.find('i');
        if (isDark) {
            icon.removeClass('fa-moon').addClass('fa-sun');
            themeToggleBtn
                .addClass('is-dark-active')
                .attr('title', 'Chuyển sang giao diện sáng')
                .attr('aria-label', 'Chuyển sang giao diện sáng')
                .attr('aria-pressed', 'true');
        } else {
            icon.removeClass('fa-sun').addClass('fa-moon');
            themeToggleBtn
                .removeClass('is-dark-active')
                .attr('title', 'Chuyển sang giao diện tối')
                .attr('aria-label', 'Chuyển sang giao diện tối')
                .attr('aria-pressed', 'false');
        }
    }

    /**
     * Áp dụng theme ('light' | 'dark') chỉ trong phạm vi #chatbot-container
     * @param {string} theme
     * @param {Object} options - { animate: boolean }
     */
    function applyTheme(theme, options) {
        var opts = options || {};
        var resolved = theme === 'dark' ? 'dark' : 'light';
        currentTheme = resolved;

        if (!chatbotContainer || !chatbotContainer.length) {
            return;
        }

        if (opts.animate && !prefersReducedMotion()) {
            if (themeSwitchTimer !== null) {
                clearTimeout(themeSwitchTimer);
            }
            chatbotContainer.addClass('is-theme-switching');
            if (themeToggleBtn && themeToggleBtn.length) {
                themeToggleBtn.removeClass('is-theme-pop');
                if (themeToggleBtn[0]) {
                    void themeToggleBtn[0].offsetWidth;
                }
                themeToggleBtn.addClass('is-theme-pop');
            }
            themeSwitchTimer = setTimeout(function() {
                chatbotContainer.removeClass('is-theme-switching');
                if (themeToggleBtn && themeToggleBtn.length) {
                    themeToggleBtn.removeClass('is-theme-pop');
                }
                themeSwitchTimer = null;
            }, 240);
        }

        chatbotContainer.attr('data-theme', resolved);
        updateThemeToggleUI(resolved);
    }

    /**
     * Đảo qua lại giữa Light Mode và Dark Mode và ghi nhớ lựa chọn
     */
    function toggleTheme() {
        var nextTheme = currentTheme === 'dark' ? 'light' : 'dark';
        applyTheme(nextTheme, { animate: true });
        saveThemePreference(nextTheme);
    }

    /**
     * Khởi tạo trạng thái theme ban đầu và gán sự kiện click cho nút toggle
     */
    function initThemeToggle() {
        applyTheme(loadSavedTheme(), { animate: false });
        if (themeToggleBtn && themeToggleBtn.length) {
            themeToggleBtn.off('click.mychatbotTheme').on('click.mychatbotTheme', function(e) {
                e.preventDefault();
                e.stopPropagation();
                toggleTheme();
            });
        }
    }

    /**
     * Initialize the chatbot (khởi tạo chatbot, gán event listeners, v.v.)
     */
    var init = function() {
        $(document).ready(function() {
            chatbotContainer = $('#chatbot-container');
            chatWindow = $('#chat-window');
            chatInput = $('#chat-input');
            sendButton = $('#send-btn');
            closeButton = $('#chatbot-close-btn');
            expandButton = $('#chatbot-expand-btn');
            themeToggleBtn = $('#chatbot-theme-toggle-btn');
            chatActionsButton = $('#chat-actions-btn');
            chatActionsMenu = $('#chat-actions-menu');
            sidebar= $('#chatbot-sidebar');
            sidebarEmpty = $('#sidebar-empty');
            sidebarContent = $('#sidebar-content');
            sidebarToggleBtn = $('#sidebar-toggle-btn');
            if (
                !chatbotContainer.length ||
                !chatWindow.length ||
                !chatInput.length ||
                !sendButton.length ||
                !closeButton.length ||
                !chatActionsButton.length ||
                !chatActionsMenu.length ||
                !sidebar.length ||
                !sidebarEmpty.length ||
                !sidebarContent.length ||
                !sidebarToggleBtn.length
            ) {
                return;
            }
            initThemeToggle();
            initResizablePanel();
            setTimeout(function() {
                autoGrowTextarea(chatInput[0], true);
            }, 0);

            chatInput.off('input').on('input', function() {
                if (inputMode === 'quiz') {
                    // Ở chế độ tạo quiz, khi người dùng nhập yêu cầu thì ẩn lỗi nếu có
                    hideQuizPromptError();
                    hideQuizDifficultyError();
                } else {
                    hideChatInputError(); // Ẩn lỗi chung của ô nhập liệu (nếu có)
                }

                if ($(this).val().trim().length > 0) {
                    autoGrowTextarea(this);
                }
                else {
                    autoGrowTextarea(this, true);
                }
            });
            chatInput.off('keypress').on('keypress', function(e) {
                // gửi tin nhắn bằng Enter
                if (e.which === 13 && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                }
            });
            // Gửi tin nhắn bằng nút Gửi
            sendButton.off('click').on('click', function(e) {
                e.preventDefault();
                sendMessage();
            });

            closeButton.off('click').on('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                toggleChatbot();
            });

            // Thêm event listener cho nút actions
            if (chatActionsButton.length) {
                chatActionsButton.off('click').on('click', function(e) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (inputMode === 'quiz') {
                        hideQuizPromptError();
                        hideQuizDifficultyError();
                    } else {
                        hideChatInputError();
                    }
                    toggleChatActionsMenu();
                });
            }

            // Thêm event listener cho nút toggle sidebar
            const closeSidebarDrawer = function() {
                sidebarEmpty.addClass('d-none');
                sidebarContent.addClass('d-none');
                chatbotContainer.removeClass('sidebar-expanded');
                $('#sidebar-backdrop').addClass('d-none');
                syncPanelSizeForCurrentState();
            };

            sidebarToggleBtn.off('click').on('click', function(e) {
                e.preventDefault();
                e.stopPropagation();

                if (inputMode === 'quiz') {
                    hideQuizPromptError();
                    hideQuizDifficultyError();
                } else {
                    hideChatInputError();
                }

                if (chatbotContainer.hasClass('sidebar-expanded')) {
                    closeSidebarDrawer();
                } else {
                    chatbotContainer.addClass('sidebar-expanded');
                    $('#sidebar-backdrop').removeClass('d-none');
                    // Kiểm tra có cuộc hội thoại nào không
                    if (NoConversation) {
                        sidebarEmpty.removeClass('d-none');
                        sidebarContent.addClass('d-none');
                    } else {
                        sidebarEmpty.addClass('d-none');
                        sidebarContent.removeClass('d-none');
                    }
                    syncPanelSizeForCurrentState();
                }
            });

            $('#sidebar-mobile-close, #sidebar-backdrop').off('click').on('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                closeSidebarDrawer();
            });

            // Thêm event listeners cho các mục trong menu
            if (chatActionsMenu.length) {
                chatActionsMenu.find('.chat-action-item').off('click').on('click', function(e) {
                    e.stopPropagation();
                    var action = $(this).data('action');
                    switch(action) {
                        case 'new_chat':
                            handleNewChat();
                            break;
                        case 'quiz_reminder':
                            handleQuizReminderClick();
                            break;
                        case 'assignment_reminder':
                            handleAssignmentReminderClick();
                            break;
                        case 'course_progress':
                            handleCourseProgressClick();
                            break;
                        case 'create_quiz':
                            handleCreateQuizClick();
                            break;
                        case 'quiz_doc_settings':
                            handleQuizDocSettingsClick();
                            break;
                    }
                    chatActionsMenu.addClass('d-none'); // Đóng menu
                    if (window.innerWidth < 768 && chatbotContainer.hasClass('sidebar-expanded')) {
                        closeSidebarDrawer();
                    }
                });
            }

            // Bắt sự kiện click vào tên học viên trên Tooltip của biểu đồ
            chatWindow.off('click', '.student-detail-link').on('click', '.student-detail-link', function(e) {
                e.preventDefault();
                e.stopPropagation(); // Ngăn sự kiện nổi bọt

                let userId = $(this).data('userid');
                let courseId = $(this).data('courseid');
                // Trích xuất tên (xóa dấu chấm tròn và phần % phía sau)
                let rawText = $(this).text();
                let studentName = rawText.replace('• ', '').split(' (')[0].trim();

                handleStudentProgressClick(courseId, userId, studentName);
            });

            // Đăng ký sự kiện cho nút Hủy chế độ tạo Quiz
            $('#btn-cancel-quiz-mode').off('click').on('click', function(e) {
                e.preventDefault();
                closeQuizMode();
            });

            // Đăng ký sự kiện cho input file để hiển thị tên file khi người dùng chọn
            $('#quiz-ai-file').off('change').on('change', displayUploadedFileName);

            // Đăng ký sự kiện cho nút Xóa file đã chọn
            $('#quiz-remove-file').off('click').on('click', function(e) {
                e.preventDefault();
                removeFileUpload();
            });

            // Đăng ký sự kiện drop, dragover và dragleave cho khu vực upload file cho hiệu ứng drag & drop
            $('.quiz-upload-area').off('dragover').on('dragover', function(e) {
                e.preventDefault();
                $(this).addClass('dragging');
            });
            $('.quiz-upload-area').off('dragleave').on('dragleave', function() {
                $(this).removeClass('dragging');
            });
            $('.quiz-upload-area').off('drop').on('drop', function(e) {
                e.preventDefault();
                $(this).removeClass('dragging');

                // Lấy file từ sự kiện drag & drop
                const files = e.originalEvent.dataTransfer.files;
                if (files && files.length) {
                    let file = files[0];
                    if (setSelectedQuizFile(file)) {
                        try {
                            $('#quiz-ai-file')[0].files = files;
                        } catch (err) {
                            // Một số trình duyệt không cho gán FileList trực tiếp; selectedQuizFile đã giữ file
                        }
                    }
                }
            });

            // Lắng nghe thay đổi số lượng câu hỏi ở mỗi độ khó để cập nhật tổng số câu hỏi
            $('#quiz-ai-easy').add($('#quiz-ai-medium')).add($('#quiz-ai-hard')).on('input', updateTotal);

            // Đóng menu khi click ra ngoài
            $(document).on('click', function(event) {
                if (chatActionsMenu && !chatActionsMenu.hasClass('d-none')) {
                    if (!$(event.target).closest('#chat-actions-container').length) {
                        chatActionsMenu.addClass('d-none');
                    }
                }
            });
        });
    };
    /**
     * Insert icon into navbar
     */
    var injectIcon = function() {
        $(document).ready(function()
        {
            var targetContainer = $('#usernavigation');
            if (targetContainer && targetContainer.length) {
                targetContainer.append(
                    $('<div>').addClass('divider border-left h-75 align-self-center ml-1 mr-3')
                );
                chatbotIcon = $('<div>').attr('id', 'chatbot-icon-trigger').append(
                    `<a href="#" class="nav-link" title="Moodle Chatbot" aria-label="Moodle Chatbot">
                        <i id="chatbot-custom-icon" class="fa-solid fa-robot"></i>
                    </a>`
                );
                targetContainer.append(chatbotIcon);
                if (chatbotIcon.length) {
                    chatbotIcon.off('click').on('click', function(e) {
                        e.preventDefault();
                        e.stopPropagation();
                        toggleChatbot();
                    });
                }
            }
        });
    };
    /**
     * Check user capability and show/hide chatbot chat actions menu accordingly
     * Kiểm tra quyền của người dùng (là học viên trong ít nhất 1 khóa học hay không, giảng viên trong ít nhất 1 khóa học hay không)
     * Một người dùng có thể là student, teacher hoặc cả 2
     * Ẩn hiện các nhóm chức năng tương ứng theo quyền người dùng trong phần chatActionsMenu
     */
    var checkCapability = function() {
        $(document).ready(function() {
            ajax.call([{
                methodname: 'local_mychatbot_check_capability',
                args: {},
                done: function(data) {
                    // Nếu data.student là true, người dùng là học viên của ít nhất 1 khóa học
                    // Nếu data.teacher là true, người dùng là giảng viên của ít nhất 1 khóa học
                    if (data && data.student) {
                        chatActionsMenu.find('.student-action').removeClass('d-none');
                    }
                    if (data && data.teacher) {
                        chatActionsMenu.find('.teacher-action').removeClass('d-none');
                    }
                },
                fail: function(ex) {
                    notification.exception(ex);
                }
            }]);
        });
    };
    return {
        init: init,
        injectIcon: injectIcon,
        checkCapability: checkCapability
    };
});