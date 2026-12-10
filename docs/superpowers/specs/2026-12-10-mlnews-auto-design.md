# MLNews — Thiết kế Bot Tự Động 100% (Telegram → OpenRouter Free → Telegram VN)

## 1. Mục tiêu & Lý do (Intent & Why)
Xây dựng lại dự án **MLNews** từ đầu theo hướng tối giản, dễ vận hành và **tự động 100%**:
- Lấy bài đăng mới từ kênh Telegram công khai `@ai_machinelearning_big_data` (`https://t.me/ai_machinelearning_big_data`).
- Dùng **LLM `:free` trên OpenRouter** để vừa lọc bỏ bài chỉ phục vụ người Nga / quảng cáo, vừa dịch & biên tập sang tiếng Việt tự nhiên cho cộng đồng AI/ML Việt Nam.
- Tự động đăng bài (text + ảnh) lên kênh Telegram tiếng Việt của người dùng qua **Telegram Bot API**.
- Chạy định kỳ hoàn toàn miễn phí trên **GitHub Actions** — không cần VPS, không cần tài khoản Telegram cá nhân (`TG_API_ID`/`TG_STRING_SESSION`).

## 2. Phạm vi: Goals, Non-goals & Anti-goals

### Goals
- **Tự động 100%:** Chạy theo lịch GitHub Actions (mỗi 30 phút), tự lấy bài mới, lọc, dịch và đăng lên kênh đích không cần duyệt tay.
- **Không trùng bài, không mất bài:** Lưu trạng thái (`last_post_id`, lịch sử xử lý gần nhất) để mỗi bài chỉ được đăng tối đa 1 lần; nếu lỗi tạm thời từ OpenRouter thì giữ nguyên vị trí để lần chạy sau thử lại.
- **Chống sập do model free:** Hỗ trợ danh sách nhiều model `:free` trên OpenRouter với cơ chế fallback tuần tự khi gặp `429`, `5xx`, timeout hoặc đầu ra không hợp lệ.
- **Khởi chạy an toàn:** Lần chạy đầu khi chưa có state chỉ đánh dấu mốc `last_post_id` tại bài mới nhất hiện có (không xả lịch sử cũ lên kênh), đồng thời hỗ trợ chạy thử `dry_run` và tùy chọn đăng thử N bài gần nhất khi kích hoạt thủ công.
- **Giữ trọn giá trị bài viết:** Bảo toàn các đường dẫn tham khảo gốc (GitHub, arXiv, HuggingFace, blog), ảnh minh họa (1 ảnh hoặc album) và thuật ngữ chuyên ngành AI/ML.

### Non-goals
- Không làm luồng duyệt tay (không có nút Approve/Reject trên Telegram, không có staging channel).
- Không dùng Telethon/MTProto userbot (không đăng nhập tài khoản Telegram cá nhân).
- Không dùng Vision LLM để OCR/kiểm tra nội dung bên trong ảnh.
- Không tải hoặc đăng lại video, GIF, audio, file đính kèm (bài chỉ có video/file mà không có text đủ nghĩa thì bỏ qua).
- Không tự sửa/xóa bài đã đăng nếu kênh nguồn chỉnh sửa về sau.

### Anti-goals (Thất bại dù hệ thống chạy không lỗi)
- Đăng nhầm bài tuyển dụng tại Nga, hội thảo offline tại Nga, dịch vụ/khóa học nội địa Nga hoặc bài PR/quảng cáo (`#реклама`, `erid`).
- Đăng lặp cùng một bài nhiều lần do lỗi giữa chừng hoặc hai workflow chạy chồng nhau.
- Bản dịch còn sót tiếng Nga (ký tự Cyrillic), sai lệch số liệu/link, vỡ cú pháp HTML Telegram, hoặc lỗi `CAPTION_TOO_LONG` (> 1024 ký tự với ảnh) / quá 4096 ký tự với text.
- Hệ thống đứng im khi một model `:free` trên OpenRouter bị quá tải hoặc bị gỡ bỏ.

## 3. Ràng buộc (Constraints)
- **Hạ tầng:** GitHub Actions (`ubuntu-latest`, Python 3.12+), miễn phí.
- **Cấu hình tối giản:** Chỉ cần 3 giá trị chính trên GitHub Actions:
  - Secret: `OPENROUTER_API_KEY`, `TG_BOT_TOKEN`
  - Variable: `TARGET_CHANNEL_ID` (ví dụ `@your_channel` hoặc `-100...`)
  - Các biến tùy chọn: `SOURCE_CHANNEL` (mặc định `ai_machinelearning_big_data`), `OPENROUTER_MODELS`, `MAX_POSTS_PER_RUN` (mặc định `8`), `INCLUDE_SOURCE_LINK` (mặc định `true`).
- **Workspace:** Xóa sạch mã nguồn `MLNews` cũ tại `C:\Users\a\Desktop\Project\MLNews` và xây dựng lại từ đầu tại cùng thư mục này (trước khi xóa cần xác nhận với người dùng xem có cần giữ lại `.env` cũ hay không).
- **An toàn chạy song song:** Workflow dùng `concurrency` (`cancel-in-progress: false`) để không bao giờ có 2 lượt chạy ghi đè `state.json` cùng lúc.

## 4. Các hướng đã cân nhắc (Approaches)

| Hướng | Mô tả | Đánh đổi | Quyết định |
| :--- | :--- | :--- | :--- |
| **A. Web Preview (`t.me/s/`) + Tự động 100% qua Bot API** | Crawl HTML công khai `t.me/s/<channel>`, lọc+dịch bằng OpenRouter `:free`, đăng thẳng qua Telegram Bot API, lưu `state/state.json` trên Git. | Gọn nhất, không cần tài khoản Telegram cá nhân, zero rủi ro khóa nick. Phụ thuộc vào trang web preview công khai (text + ảnh). | **Đã chọn** — khớp hoàn toàn yêu cầu tự động 100%, miễn phí và tối giản. |
| **B. Web Preview + Bot duyệt nút bấm (`getUpdates`)** | Bot gửi bản nháp vào chat riêng kèm nút `✅/❌`, poll `getUpdates` theo cron trước khi đăng. | Phức tạp hơn (quản lý hàng đợi chờ duyệt, độ trễ theo cron). | **Loại** — người dùng chốt chạy tự động 100%, bỏ duyệt tay. |
| **C. Telethon Userbot + Tự động 100%** | Dùng MTProto đọc nguồn thay vì `t.me/s/`. | Đọc sâu lịch sử/media tốt hơn nhưng đòi hỏi `TG_API_ID`, `TG_API_HASH`, `TG_STRING_SESSION` và bảo trì session cá nhân. | **Loại** — không cần thiết vì `t.me/s/ai_machinelearning_big_data` đã kiểm tra truy cập công khai bình thường (`HTTP 200`). |

## 5. Thiết kế chi tiết (Architecture & Behavior)

### 5.1. Luồng xử lý (Pipeline)
```text
GitHub Actions (cron mỗi 30 phút / workflow_dispatch)
  │
  ▼ 1. Đọc state/state.json (last_post_id, recent_posts)
  │
  ▼ 2. Crawl https://t.me/s/ai_machinelearning_big_data
  │     - Lùi trang bằng ?before=<id> nếu cần (tối đa 3 trang) để lấy đủ bài > last_post_id
  │     - Bỏ service messages & bài không có text
  │     - Sắp xếp theo post_id tăng dần, cắt tối đa MAX_POSTS_PER_RUN bài
  │
  ▼ 3. Với từng bài (tuần tự):
  │     - Lọc nhanh (rule) các dấu hiệu quảng cáo rõ ràng (#реклама, erid=)
  │     - Gọi OpenRouter (:free + fallback list) 1 request duy nhất trả JSON:
  │       {keep, reason, category, title_vi, body_vi}
  │     - Hậu kiểm: JSON hợp lệ, nếu keep=true thì không sót Cyrillic
  │     - Nếu keep=false → ghi status="skipped", cập nhật last_post_id
  │     - Nếu keep=true → format HTML an toàn + tải ảnh (nếu có) + gửi Telegram Bot API
  │       → ghi status="published", cập nhật last_post_id
  │     - Nếu lỗi tạm thời (hết quota/429/timeout toàn bộ model) → tăng retry_count cho post_id,
  │       DỪNG vòng lặp và CHƯA tăng last_post_id để lần sau chạy lại
  │     - Nếu lỗi nội dung/cố định (Telegram 4xx không phải 429) hoặc đã lỗi quá 3 lần chạy
  │       (poison-pill guard) → ghi status="failed_skipped" và TIẾN last_post_id qua để không kẹt bot
  │
  ▼ 4. Lưu state/state.json và commit lên Git (chỉ khi state thay đổi)
```

### 5.2. Trích xuất dữ liệu từ `t.me/s/`
- Dùng `httpx` + `BeautifulSoup4` parse mỗi khối `.tgme_widget_message`:
  - `post_id`: số nguyên từ thuộc tính `data-post` (`ai_machinelearning_big_data/<id>`).
  - `url`: `https://t.me/ai_machinelearning_big_data/<id>`.
  - `published_at`: từ `<time datetime="...">`.
  - `text`: nội dung từ `.tgme_widget_message_text`, bảo toàn cấu trúc xuống dòng và các URL thật từ thẻ `<a href="...">` (không để mất link ẩn trong chữ).
  - `photo_urls`: trích xuất URL ảnh từ `.tgme_widget_message_photo_wrap` (thuộc tính `style="background-image:url('...')"`, hỗ trợ cả bài đơn ảnh và album nhiều ảnh).
  - Bỏ qua bài rỗng text hoặc bài chỉ có video/file/sticker mà không có nội dung chữ đủ nghĩa.

### 5.3. Lọc & Dịch bằng OpenRouter `:free`
- **1 lần gọi gộp (Single-pass JSON):**
  - Input gửi LLM: nội dung text gốc (đã giữ link), danh sách URL trích xuất.
  - Output JSON bắt buộc:
    ```json
    {
      "keep": true,
      "reason": "Lý do ngắn gọn bằng tiếng Việt",
      "category": "#LLM",
      "title_vi": "Tiêu đề ngắn gọn, rõ ý bằng tiếng Việt",
      "body_vi": "Nội dung đã dịch và biên tập tự nhiên bằng tiếng Việt, giữ nguyên link gốc"
    }
    ```
- **Chính sách lọc:**
  - **Loại (`keep: false`):** Bài quảng cáo/PR/khóa học trả phí (`#реклама`, mã `erid`, promo kênh khác), tin tuyển dụng làm việc tại Nga, hội thảo/sự kiện offline ở Nga, tin pháp lý/chính sách/dịch vụ chỉ dành cho người dùng tại Nga (ví dụ chương trình nội địa Sber/Yandex/VK/T-Bank).
  - **Giữ (`keep: true`):** Tin tức AI/ML/Data toàn cầu, paper nghiên cứu, model mới, công cụ/repo open-source, benchmark, kiến thức kỹ thuật hữu ích cho người dùng AI tại Việt Nam (dù bài gốc viết bằng tiếng Nga).
- **Chính sách dịch:**
  - Tiếng Việt tự nhiên, văn phong công nghệ dễ đọc.
  - Giữ nguyên thuật ngữ AI/ML phổ biến (LLM, Agent, RAG, Fine-tuning, Inference, Benchmark, SOTA, Open-source...).
  - Bảo toàn tuyệt đối số liệu, tên model, tên công ty và đường dẫn gốc.
- **Fallback & Hậu kiểm:**
  - Danh sách model `:free` mặc định có thể cấu hình qua biến `OPENROUTER_MODELS` (3–4 model dự phòng).
  - Khi model gặp `429`/`5xx`/timeout, lỗi parse JSON, hoặc bản dịch còn sót ký tự Cyrillic (`[\u0400-\u04FF]`): tự động chuyển sang model tiếp theo trong danh sách.
  - Nếu tất cả model đều lỗi cho 1 bài:
    - *(Quyết định đề xuất — Poison-pill guard):* Phân biệt lỗi tạm thời (`429`/`5xx`/timeout/mạng) và lỗi cố định/nội dung. Lưu `retry_counts` theo `post_id` trong `state/state.json`. Khi 1 bài thất bại ở mọi model, dừng lượt chạy để thử lại ở lần cron sau (chưa tăng `last_post_id`). Nếu cùng 1 bài thất bại quá **3 lần chạy** (hoặc bị Telegram từ chối với lỗi `4xx` không phải `429`), tự động đánh dấu `status="failed_skipped"` kèm lý do và **tiến `last_post_id` qua** để một bài lỗi đơn lẻ không bao giờ làm kẹt toàn bộ pipeline tự động.

### 5.4. Format & Đăng lên Telegram (Bot API)
- Render sang HTML an toàn của Telegram (`html.escape` cho văn bản thường, chỉ dùng thẻ hợp lệ `<b>`, `<a href="...">`, `<code>`).
- Cuối bài gắn hashtag chủ đề (ví dụ `#LLM`, `#AI`, `#OpenSource`, `#Paper`) và dòng link nguồn gốc (nếu `INCLUDE_SOURCE_LINK=true`).
- Xử lý độ dài & media:
  - **Không có ảnh:** gửi `sendMessage` (tự tách thành 2 tin nhắn gọn theo đoạn nếu > 4096 ký tự).
  - **1 ảnh & nội dung ≤ 1024 ký tự:** tải bytes ảnh và gửi `sendPhoto` với caption là toàn bộ bài.
  - **2–10 ảnh & nội dung ≤ 1024 ký tự:** tải bytes các ảnh và gửi `sendMediaGroup` với caption gắn ở ảnh đầu.
  - **Có ảnh nhưng nội dung > 1024 ký tự:** gửi ảnh/album với caption là tiêu đề `<b>title_vi</b>`, sau đó gửi ngay `sendMessage` chứa nội dung đầy đủ (không cắt xén thông tin).
  - Nếu tải ảnh từ CDN lỗi: fallback gửi bài dạng text (`sendMessage`) để không làm tắc pipeline.

### 5.5. Quản lý State & GitHub Actions
- File `state/state.json` lưu trực tiếp trong repo (chỉ chứa `last_post_id`, `updated_at`, `retry_counts`, và tối đa 200 mục `recent_posts` gần nhất với `post_id`, `status`, `reason`, `model_used` — tuyệt đối không chứa secret hay nội dung nhạy cảm).
- Lần chạy đầu (`last_post_id == 0`): mặc định đặt `last_post_id` bằng ID bài mới nhất hiện có trên kênh nguồn và kết thúc (không đăng lịch sử cũ). Hỗ trợ chạy tay `workflow_dispatch` với `init_count` (mặc định `0`, có thể nhập `1..5` nếu muốn đăng thử ngay vài bài gần nhất).
- Chế độ `dry_run=true`: chạy toàn bộ crawl + lọc + dịch, in tóm tắt ra log/file local, **không** gửi lên Telegram và **không** ghi đè `state/state.json`.
- Workflow `.github/workflows/run.yml`:
  - `schedule: cron: '*/30 * * * *'`
  - `workflow_dispatch` với input `dry_run` (default `false`), `max_posts` (default `8`), `init_count` (default `0`).
  - `permissions: contents: write`, `concurrency: { group: mlnews-auto, cancel-in-progress: false }`.
  - Sau khi chạy xong (không phải dry-run), nếu `state/state.json` thay đổi thì commit & push bằng `github-actions[bot]`.

## 6. Phần để Builder chủ động quyết định (Left to the Builder)
- Tổ chức cấu trúc thư mục Python (`src/mlnews/...`, `tests/...`, `pyproject.toml`, `requirements.txt`).
- Chọn danh sách cụ thể 3–4 model `:free` mặc định đang hoạt động ổn định trên OpenRouter (và cho phép override dễ dàng qua biến môi trường `OPENROUTER_MODELS`).
- Thiết kế bộ unit test offline (mock HTML `t.me/s/`, mock OpenRouter & fallback, test hậu kiểm Cyrillic, test tách tin nhắn > 1024 / > 4096 ký tự, test state không tiến khi lỗi).
- Viết `README.md` ngắn gọn, rõ ràng hướng dẫn tạo Bot, lấy OpenRouter key, cấu hình GitHub Secrets/Variables và bật chạy trong 5 phút.
