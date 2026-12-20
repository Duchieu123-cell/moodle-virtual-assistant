# Moodle Virtual Assistant Backend

Backend RESTful API xây dựng trên nền tảng **FastAPI**, đảm nhận xử lý các tác vụ AI/Machine Learning, RAG (Retrieval-Augmented Generation), Hybrid Search và phân tích dữ liệu học tập cho plugin trợ lý ảo **`local_mychatbot`** trên **Moodle 4.5.x (Moodle 405)**.

---

## Mục lục

- [Kiến trúc & Luồng phối hợp với Moodle](#kiến-trúc--luồng-phối-hợp-với-moodle)
- [Dual-Storage Hybrid Search (Pinecone + Elasticsearch)](#dual-storage-hybrid-search-pinecone--elasticsearch)
- [Các module AI & Chức năng chính](#các-module-ai--chức-năng-chính)
- [Danh sách API Endpoints](#danh-sách-api-endpoints)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Cài đặt & Khởi chạy](#cài-đặt--khởi-chạy)
- [Ghi chú tích hợp Moodle (`mychatbot/`)](#ghi-chú-tích-hợp-moodle-mychatbot)

---

## Kiến trúc & Luồng phối hợp với Moodle

Hệ thống vận hành theo mô hình tách biệt giữa Moodle LMS (Client/Plugin) và FastAPI Server (AI/ML Engine), giao tiếp qua HTTP REST (JSON và `multipart/form-data`):

1. **Luồng yêu cầu (Request)**: Người dùng tương tác trên giao diện AMD JavaScript (`mychatbot/amd/src/chatbot.js`) -> gọi `core/ajax` tới Moodle External Function (`mychatbot/classes/external/*.php`) hoặc kích hoạt Event Observer (`mychatbot/classes/event/observer/*.php`) -> Moodle PHP truy vấn CSDL cục bộ và chuyển tiếp HTTP Request (`cURL`) tới địa chỉ `local_mychatbot/fastapi_url` của FastAPI Server.
2. **Luồng phản hồi (Response)**: FastAPI xử lý logic AI/ML/Vector DB -> trả về JSON -> Moodle lưu lịch sử/nhật ký vào các bảng `mdl_local_mychatbot_*` và phản hồi lại cho AMD JS hiển thị lên giao diện chat, biểu đồ tiến độ, thẻ nhắc nhở hoặc bản xem trước câu hỏi Quiz.

```mermaid
flowchart LR
    subgraph Moodle ["Moodle 4.5.x (Plugin local_mychatbot)"]
        UI["AMD JS UI<br/>(chatbot.js)"]
        EXT["External Functions / Observers<br/>(PHP cURL)"]
        MDB[("Moodle MySQL DB<br/>mdl_local_mychatbot_*")]
        UI -->|"core/ajax"| EXT
        EXT <-->|"$DB API"| MDB
    end

    subgraph FastAPI ["FastAPI Server (src/main.py)"]
        API["RESTful API Routers"]
        IC["Intent Classifier<br/>(MiniLM + SVM)"]
        BOTS["Chat / Analyze / QuizGen /<br/>DocsSuggest / Reminder Bots"]
        ING["PDF & Vision Pipeline<br/>(PyMuPDF + Groq Vision)"]
        API --> IC --> BOTS
        API --> ING
    end

    subgraph VectorDB ["Dual-Storage Hybrid Search"]
        PC[("Pinecone Serverless<br/>768-dim Cosine")]
        ES[("Elasticsearch<br/>vi_index / vi_search_analyzer")]
        RR["EnsembleRetriever (0.5 / 0.5)<br/>+ Cross-Encoder Rerank"]
        PC --> RR
        ES --> RR
    end

    EXT -->|"HTTP JSON / Multipart"| API
    API -->|"JSON Response"| EXT
    EXT -->|"AJAX JSON"| UI
    ING -->|"uuid5 Upsert"| PC
    ING -->|"uuid5 Bulk Index"| ES
    BOTS --> RR
```

### Luồng Text-to-SQL đa bước (`chat_bot/query_bot`)
Khi người dùng hỏi thông tin cá nhân/học vụ trong Moodle (nhãn Intent `2`), quy trình phối hợp diễn ra qua 2–3 vòng gọi API:
1. Moodle (`send_message.php`) gửi câu hỏi tới `POST /chat` -> FastAPI trả về câu lệnh `SELECT` với cú pháp bảng `{table}` của Moodle (`{"type": "sql_response", "sql_query": "..."}`).
2. Moodle thực thi trực tiếp `$DB->get_records_sql($sql_code)` trên CSDL Moodle. Nếu gặp lỗi SQL, Moodle gửi kèm lỗi tới `POST /fix_sql` để AI tự sửa (tối đa 2 lần thử).
3. Sau khi có dữ liệu, Moodle gửi `sql_result` tới `POST /get_sql_answer` để FastAPI tổng hợp câu trả lời tiếng Việt thân thiện ở dạng HTML.

---

## Dual-Storage Hybrid Search (Pinecone + Elasticsearch)

Thay vì phụ thuộc vào một cơ sở dữ liệu duy nhất, module `src/modules/vector_database/vector_db.py` (`VectorDatabase`) áp dụng chiến lược **lưu trữ kép đồng bộ** trên cùng chỉ mục **`moodle-files`** với ID chunk tất định (`uuid5`) để phục vụ tìm kiếm lai (Hybrid Search):

1. **Không gian Vector — Pinecone (Semantic Search)**:
   - Tự động kiểm tra và khởi tạo index serverless **`moodle-files`** (`cloud="aws"`, `region="us-east-1"`, `dimension=768`, `metric="cosine"`) nếu chưa tồn tại trên Pinecone.
   - Mã hóa nội dung tài liệu thành vector chuẩn hóa 768 chiều bằng mô hình đa ngôn ngữ `sentence-transformers/paraphrase-multilingual-mpnet-base-v2`.
2. **Không gian Từ vựng — Elasticsearch (Keyword/Lexical Search)**:
   - Can thiệp sâu vào `settings` và `mappings` khi khởi tạo index `"moodle-files"` thay vì dùng cấu hình mặc định:
     - **`vi_index_analyzer`**: Dùng `tokenizer: "vi_tokenizer"` kết hợp filter `lowercase` để tách từ ghép tiếng Việt chính xác khi lập chỉ mục.
     - **`vi_search_analyzer`**: Dùng `tokenizer: "vi_tokenizer"` kết hợp `lowercase` và `my_synonym_graph` (`synonym_graph`, `expand: True`) nạp từ danh sách từ đồng nghĩa chuyên ngành Anh–Việt trong `src/modules/vector_database/synonyms.py`.
     - **Custom `ElasticsearchBM25Retriever`**: Truy vấn `bool` với `must.match` trên trường `text`, hỗ trợ lọc cứng (`strict_filter=True`) hoặc `should.match_phrase` trên `metadata.course_name` (`boost: 2.0`) để ưu tiên tài liệu đúng môn học, tự động cô lập lỗi nếu index chưa tồn tại.
   - *Lưu ý*: Node **Elasticsearch 9.3.0** cần cài đặt plugin `elasticsearch-analysis-vietnamese-9.3.0` (`duydo`) cung cấp tokenizer `vi_tokenizer` (nếu Elasticsearch không khả dụng hoặc chưa có index, hệ thống vẫn tiếp tục trả về kết quả từ Pinecone).
3. **Hợp nhất & Xếp hạng lại (Fusion & Reranking)**:
   - Kết hợp ứng viên từ Pinecone và Elasticsearch qua `EnsembleRetriever` (`weights=[0.5, 0.5]`), sau đó khử trùng lặp theo nội dung.
   - Mở rộng truy vấn theo từ đồng nghĩa dạng round-robin (`_expand_query_with_synonyms`, giới hạn `max_expansion=4` để tránh nghẽn CPU).
   - Chấm điểm lại từng cặp `(query_variant, document)` bằng `CrossEncoder("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", activation_fn=nn.Sigmoid())` trên worker thread (`asyncio.to_thread`), lấy điểm **Max-Pooling**, cộng điểm thưởng môn học (`+0.15`, tối đa `1.0` khi `strict_filter=False`) và lọc theo ngưỡng `threshold`.

---

## Các module AI & Chức năng chính

| Module (`src/modules/`) | Công nghệ / Thuật toán | Vai trò chính |
| :--- | :--- | :--- |
| `intent_classifier` | `all-MiniLM-L6-v2` + `StandardScaler` + `SVC` | Phân loại tin nhắn `/chat` thành 3 luồng: `1` (RAG), `2` (Query SQL), `3` (Talk). Dùng ngưỡng tự tin `0.75` (fallback an toàn về RAG). |
| `chat_bot/rag_bot` | `QueryRefiner` (VI↔EN), Hybrid Search, Groq LLM, Tavily / DDGS | Tinh chỉnh & dịch song ngữ câu hỏi, tìm kiếm song song, chọn lọc tài liệu bằng JSON schema, fallback tìm kiếm Web 2 tầng bất đồng bộ (`AsyncTavilyClient` + `DDGS`/`httpx`/`lxml`), trả về HTML + nguồn trích dẫn. |
| `chat_bot/query_bot` | Groq LLM, Moodle `{table}` schema | Sinh MySQL `SELECT`, tự sửa lỗi SQL, kiểm soát bảo mật bắt buộc lọc `user_id` với quyền `student`, diễn giải kết quả thành HTML. |
| `chat_bot/talk_bot` | Groq LLM | Giao tiếp tự nhiên và giới thiệu tính năng hệ thống. |
| `file_processor` & `vision_processor` | PyMuPDF (`pymupdf`), Pillow, Groq Vision | Làm sạch header/footer lặp, tách bảng thành Markdown không lặp chữ, bỏ qua trang mục lục/rác, chuẩn hóa Unicode `NFC`, phân tích sơ đồ/biểu đồ (render 2x PNG, bỏ qua ảnh trang trí qua cờ `SKIP_IMAGE`). |
| `analyze_bot` | `scikit-learn` (`LogisticRegression`), Hybrid Search (`strict_filter=True`), Groq LLM | Phân tích đa tín hiệu lớp học & học viên, phát hiện hoạt động gây nghẽn (bottleneck), dự báo điểm rủi ro ML (`0–100`), đối chiếu tài liệu PDF và theo dõi xu hướng snapshot theo thời gian. |
| `docs_suggest_bot` | Hybrid Search (`threshold=0.85`), Groq LLM | Đối chiếu câu hỏi/đáp án quiz với giáo trình để đề xuất tài liệu ôn tập cho quiz mới hoặc quiz điểm thấp (`lowscore`). |
| `quiz_gen_bot` | `asyncio.gather`, Bloom's Taxonomy, JSON Mode | Sinh câu hỏi trắc nghiệm 4 lựa chọn song song theo 3 mức độ nhận thức (`Remember`, `Understand`, `Apply`) từ chủ đề và/hoặc file PDF tải lên. |
| `reminder_bot` | Multi-Armed Bandit (**Thompson Sampling**), Heuristic Scheduling | Sắp xếp độ ưu tiên Assignment; chọn chiến lược nhắc nhở Quiz tối ưu theo thói quen học viên (`Beta(alpha, beta)` qua 5 arms) và đề xuất khung giờ học hợp lý (08:00–22:00). |

---

## Danh sách API Endpoints

| Method | Endpoint | Mô tả | Caller phía Moodle (`mychatbot/`) |
| :--- | :--- | :--- | :--- |
| `GET` | `/status` | Kiểm tra trạng thái hoạt động của FastAPI server | `external/check_status.php` |
| `POST` | `/chat` | Tiếp nhận tin nhắn chat, phân loại Intent và định tuyến RAG / SQL / Talk | `external/send_message.php` |
| `POST` | `/fix_sql` | Sửa câu lệnh SQL dựa trên mã SQL lỗi và thông báo lỗi từ Moodle DB | `external/send_message.php` |
| `POST` | `/get_sql_answer` | Chuyển đổi dữ liệu `sql_result` thành câu trả lời HTML tiếng Việt | `external/send_message.php` |
| `POST` | `/ingest/file` | Tiếp nhận file (`multipart/form-data`) và xử lý lập chỉ mục nền (`BackgroundTasks`) | `event/observer/course_module_created.php`, `course_module_updated.php` |
| `POST` | `/analyze/course` | Phân tích thống kê điểm số và nhóm học viên trong khóa học | `external/analyze_course_progress.php` |
| `POST` | `/analyze/student` | Phân tích chi tiết kết quả Quiz/Assignment của một học viên | `external/analyze_student_progress.php` |
| `POST` | `/docs_suggest` | Gợi ý tài liệu cần ôn tập cho danh sách Quiz | `external/get_doc_needed_for_quiz.php` |
| `POST` | `/generate_quiz` | Sinh bộ câu hỏi trắc nghiệm theo mức độ dễ/trung bình/khó | `external/generate_quiz.php` |
| `POST` | `/reminder/assignment` | Tạo nhắc nhở và phân loại mức độ ưu tiên các bài Assignment sắp hết hạn | `external/get_assignment_reminder_history.php` |
| `POST` | `/reminder/quiz` | Xếp hạng ưu tiên Quiz (Thompson Sampling) và gợi ý khung giờ làm bài | `external/get_quiz_reminder_history.php`, `event/observer/attempt_submitted.php` |

---

## Cấu trúc thư mục

```text
Moodle_VirtualAssistant_BE/
├── src/
│   ├── main.py                      # Khởi tạo FastAPI app, CORS, AppException handler & đăng ký routers
│   ├── core/
│   │   ├── config.py                # Quản lý biến môi trường qua Pydantic BaseSettings (.env)
│   │   └── exception.py             # Định nghĩa AppException, InternalServerError, NotFoundError
│   └── modules/
│       ├── analyze_bot/             # Phân tích đa tín hiệu, ML Risk Predictor & RAG gợi ý tài liệu
│       ├── chat_bot/                # Điều phối chat (rag_bot, query_bot, talk_bot)
│       ├── docs_suggest_bot/        # Đề xuất tài liệu ôn tập cho quiz
│       ├── file_processor/          # Trích xuất PDF, bảng Markdown & lọc trang rác (PyMuPDF)
│       ├── file_upload/             # Endpoint /ingest/file chạy BackgroundTasks
│       ├── intent_classifier/       # Dataset, model SVM đã train (.pkl) & script đánh giá
│       ├── quiz_gen_bot/            # Sinh câu hỏi trắc nghiệm theo thang Bloom
│       ├── reminder_bot/            # Nhắc nhở Assignment/Quiz (Thompson Sampling + Scheduling)
│       ├── status_check/            # Health check /status
│       ├── vector_database/         # Hybrid Search (Pinecone + Elasticsearch + CrossEncoder + synonyms)
│       └── vision_processor/        # Phân tích hình ảnh/sơ đồ trên slide/giáo trình qua Groq Vision
├── mychatbot/                       # Bản sao tham chiếu plugin Moodle 4.5.x (local_mychatbot)
├── compose.yaml                     # Docker Compose local dev (fastapi-app + elasticsearch vi_tokenizer + kibana trên assistant_net)
├── Dockerfile                       # Multi-stage python:3.12-slim-bookworm + uv (PyTorch CPU, không chứa dev deps)
├── pyproject.toml                   # Khai báo direct dependencies, nhóm dev & PyTorch CPU index
├── uv.lock                          # File khóa đa nền tảng (Windows/Linux + SHA256 hashes)
├── .python-version                  # Phiên bản Python mục tiêu (3.12)
└── README.md
```

---

## Cài đặt & Khởi chạy

### 1. Yêu cầu môi trường
- **Python 3.12**
- **Elasticsearch 9.3.0** đang chạy và đã cài đặt plugin `elasticsearch-analysis-vietnamese-9.3.0` (`duydo`) cung cấp tokenizer `vi_tokenizer`
- Tài khoản **Pinecone** (API Key) và **Groq** (API Key)

### 2. Cấu hình biến môi trường
Tạo file `.env` ở thư mục gốc của dự án (tham khảo cấu hình trong `src/core/config.py` hoặc `.env.example`):

```env
PINECONE_API_KEY=your_pinecone_api_key
GROQ_API_KEY=your_groq_api_key
ES_URL=http://localhost:9200
PROJECT_NAME=virtual_assistant
# Tùy chọn (nếu để trống hệ thống sẽ tự fallback sang DDGS + httpx/lxml)
TAVILY_API_KEY=your_tavily_api_key
```

> Lưu ý: Không đưa API key thật vào lịch sử Git khi triển khai thực tế.

### 3. Chạy trực tiếp bằng Python (Local với `uv`)

Dự án quản lý môi trường và thư viện theo chuẩn **`pyproject.toml` + `uv`** (xem thêm [docs.astral.sh/uv](https://docs.astral.sh/uv/)). Luôn chạy lệnh từ **thư mục gốc của repository** để các đường dẫn tương đối của model (như `src/modules/intent_classifier/model_storage/intent_classifier.pkl`) được nạp chính xác:

```bash
# Cài đặt đầy đủ dependencies (gồm cả nhóm dev: matplotlib, seaborn, deptry) vào .venv
uv sync --frozen
# (Hoặc chỉ cài production: uv sync --frozen --no-dev)

# Khởi chạy FastAPI server (tự dùng đúng Python trong .venv)
uv run uvicorn src.main:app --host 0.0.0.0 --port 8000 --reload
```

Quản lý thư viện khi phát triển thêm tính năng:
```bash
uv add <package>              # Thêm thư viện production & tự cập nhật pyproject.toml + uv.lock
uv add --dev <package>        # Thêm thư viện dev/test/eval
uv remove <package>           # Gỡ thư viện cùng toàn bộ transitive dependencies thừa
uv run deptry src             # Kiểm tra định kỳ thư viện thừa/thiếu trong src/
```

Sau khi khởi động thành công, truy cập tài liệu OpenAPI tương tác tại: `http://127.0.0.1:8000/docs`.

> **Lưu ý khi khởi động**: Quá trình import `src.main` sẽ khởi tạo singleton `VectorDatabaseSingleton` và `IntentClassifierSingleton` (tải mô hình HuggingFace embedding, Cross-Encoder reranker, MiniLM và kiểm tra kết nối Pinecone/Elasticsearch), nên lần khởi chạy đầu tiên sẽ cần thời gian tải model.

### 4. Chạy bằng Docker (Docker Compose — Khuyến nghị)

File `compose.yaml` đã đóng gói sẵn cả 3 dịch vụ **`elasticsearch`** (kèm plugin `vi_tokenizer`), **`kibana`** và **`fastapi-app`** trong cùng mạng nội bộ **`assistant_net`**.

Tạo file `.env.docker` chứa các API key (không cần trỏ `ES_URL` sang `host.docker.internal` vì `compose.yaml` tự động ghi đè `ES_URL=http://elasticsearch:9200` trong mạng nội bộ), sau đó chạy:

```bash
# Nếu trước đây từng chạy stack ES riêng trong thư mục con, dừng trước để tránh trùng container es-vi / cổng 9200, 5601
docker compose -f elasticsearch-analysis-vietnamese-9.3.0/docker-compose.yaml down

# Khởi chạy toàn bộ stack local (thêm --build nếu cần build lại image)
docker compose up -d
```

Các địa chỉ truy cập trên máy local sau khi stack khởi chạy:
- **FastAPI OpenAPI Docs**: `http://127.0.0.1:8000/docs`
- **Elasticsearch REST API**: `http://127.0.0.1:9200`
- **Kibana Dev Tools / UI**: `http://127.0.0.1:5601`

Cấu hình trong `compose.yaml` đã gắn sẵn:
- **Mạng nội bộ `assistant_net` + `healthcheck`**: `kibana` và `fastapi-app` chỉ khởi chạy sau khi `elasticsearch` đạt trạng thái `healthy` và giao tiếp trực tiếp qua `http://elasticsearch:9200`.
- **Bind mount `./elasticsearch-analysis-vietnamese-9.3.0/data:/usr/share/elasticsearch/data`**: Bảo toàn dữ liệu chỉ mục Elasticsearch local hiện có.
- **Bind mount `./src:/code/src`**: Khi sửa code Python trong `src/` trên VS Code, bạn **không cần xóa container hay `docker build` lại** — chỉ cần bấm **1 nút Restart (↻)** trên Docker Desktop (hoặc mở dòng `command` `--reload` trong `compose.yaml` nếu muốn tự reload mỗi khi lưu file).
- **Named volume `hf_cache:/root/.cache/huggingface`**: Giữ vĩnh viễn ~1.65 GB model HuggingFace giữa các lần restart/rebuild.
- **Named volume `ingest_files:/code/files`**: Lưu bền vững hàng đợi SQLite (`ingest_jobs.db`) và file staging.

Khi thay đổi `.env.docker`: chạy `docker compose up -d`. Khi thêm/sửa thư viện trong `pyproject.toml` / `uv.lock` hoặc `Dockerfile`: chạy `docker compose up -d --build`.

### 5. Huấn luyện lại & Đánh giá Intent Classifier (tùy chọn)

Khi cập nhật dữ liệu trong `src/modules/intent_classifier/data/intent_dataset.json`:

```bash
# Huấn luyện và ghi đè file intent_classifier.pkl (chạy từ thư mục gốc)
uv run python -c "from src.modules.intent_classifier.main import IntentClassifier; IntentClassifier().train()"

# Chạy báo cáo đánh giá Precision/Recall/F1 & Confusion Matrix (cần nhóm dev từ `uv sync`)
cd src/modules/intent_classifier
uv run python evaluate_model.py
```

---

## Ghi chú tích hợp Moodle (`mychatbot/`)

- Thư mục `mychatbot/` trong repository là **bản sao tham chiếu** của local plugin `local_mychatbot` cài trên Moodle 4.5.x, dùng để đối chiếu cấu trúc bảng XMLDB (`mychatbot/db/install.xml`), External Functions (`mychatbot/db/services.php`), Event Observers (`mychatbot/db/events.php`) và giao diện AMD (`mychatbot/amd/src/chatbot.js`).
- Trong cài đặt plugin Moodle (`mychatbot/settings.php`), địa chỉ mặc định của backend là `http://127.0.0.1:8000`.
- Lưu ý hiện trạng pipeline nạp tài liệu: Event Observer phía Moodle bắt các file `.pdf`, `.docx`, `.txt`, tuy nhiên `FileProcessService.process_file` ở backend hiện mới hỗ trợ trích xuất định dạng `application/pdf`.
