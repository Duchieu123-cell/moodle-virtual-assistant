# syntax=docker/dockerfile:1
FROM moodlehq/moodle-php-apache:8.2

ARG MOODLE_TAG=v4.5.8
ENV APACHE_DOCUMENT_ROOT=/var/www/html \
    TZ=Asia/Ho_Chi_Minh

# Đảm bảo có curl, ca-certificates và tzdata để đồng bộ múi giờ Asia/Ho_Chi_Minh
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates tzdata && \
    ln -snf /usr/share/zoneinfo/Asia/Ho_Chi_Minh /etc/localtime && \
    echo "Asia/Ho_Chi_Minh" > /etc/timezone && \
    rm -rf /var/lib/apt/lists/*

# Tải mã nguồn Moodle cố định đúng tag v4.5.8 (khớp môi trường phát triển local) vào /var/www/html
RUN rm -rf /var/www/html/* && \
    curl -fsSL "https://github.com/moodle/moodle/archive/refs/tags/${MOODLE_TAG}.tar.gz" \
        | tar -xz --strip-components=1 -C /var/www/html

# Cấu hình PHP production phù hợp Moodle 4.5 + upload PDF 64MB + timeout LLM 180s + múi giờ VN
RUN cat <<'EOF' > /usr/local/etc/php/conf.d/99-moodle-prod.ini
date.timezone = Asia/Ho_Chi_Minh
max_input_vars = 5000
upload_max_filesize = 64M
post_max_size = 64M
memory_limit = 256M
max_execution_time = 180
opcache.enable = 1
opcache.enable_cli = 0
opcache.memory_consumption = 128
opcache.max_accelerated_files = 10000
opcache.revalidate_freq = 60
EOF

# Đóng gói plugin local_mychatbot (đã có sẵn amd/build/chatbot.min.js)
COPY mychatbot /var/www/html/local/mychatbot

# Cài config.php và entrypoint.sh (chuẩn hóa LF chống lỗi CRLF khi build từ Windows)
COPY deploy/moodle/config.php /var/www/html/config.php
COPY deploy/moodle/entrypoint.sh /usr/local/bin/moodle-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/moodle-entrypoint.sh && \
    chmod 0644 /var/www/html/config.php && \
    chmod 0755 /usr/local/bin/moodle-entrypoint.sh && \
    mkdir -p /var/www/moodledata && \
    chown -R www-data:www-data /var/www/moodledata && \
    chmod 0770 /var/www/moodledata

EXPOSE 80

ENTRYPOINT ["/usr/local/bin/moodle-entrypoint.sh"]
CMD ["apache2-foreground"]
