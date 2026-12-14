# Hourly Vibe-Coded Product Spotlight — Thiết kế thay thế Daily AI Ideas Digest

## 1. Mục đích & Bối cảnh
Thay thế hoàn toàn luồng **Daily AI Ideas Digest** (`1 bài tổng hợp/ngày`) bằng luồng **Hourly Vibe-Coded Product Spotlight**: chạy **1 lần mỗi 1 giờ**, mỗi lần chỉ chọn **1 sản phẩm chạy thật** (SaaS, web app, mobile app, công cụ cho người dùng cuối — ưu tiên sản phẩm xây dựng bằng Vibe Coding như Lovable, Bolt, Cursor, Claude Code, v0, Replit) để phân tích chi tiết bằng tiếng Việt và đăng lên kênh `@AIVN_NEWS`.

Mục tiêu cốt lõi phục vụ người đọc Việt Nam muốn **học ý tưởng sản phẩm thật đang vận hành** (bài toán thực tế, tính năng, cách tạo giá trị/kiếm tiền, gợi ý áp dụng tại Việt Nam), **không** lấy repo GitHub open-source hay thư viện code để học lập trình.

---

## 2. Phạm vi, Không thuộc phạm vi & Tiêu chí thất bại (Goals, Non-Goals, Anti-Goals)

### Goals
- Thay thế hành vi của `python -m mlnews digest`, `.github/workflows/digest.yml`, `state/digest_state.json`, và cập nhật tài liệu liên quan mà không ảnh hưởng luồng relay 15 phút (`run.yml` / `pipeline.py`).
- Giữ nguyên đường dẫn workflow `.github/workflows/digest.yml` để webhook/công việc hẹn giờ trên `cron-job.org` (nếu có) không bị đứt liên kết, chỉ cần chỉnh chu kỳ chạy sang 1 giờ.
- Lấy ứng viên từ các nguồn sản phẩm chạy thật (live product directories, feeds, Show HN đã lọc link app), tải thêm nội dung từ landing page của sản phẩm được chọn để LLM viết bài sâu, có chi tiết xác thực.
- Chỉ đánh dấu vào `seen_urls` những URL đã xử lý dứt điểm (đã đăng hoặc bị loại), bảo toàn các ứng viên còn lại cho các giờ tiếp theo.

### Non-Goals
- Không dùng headless browser (Playwright/Selenium) trong GitHub Actions; chỉ dùng HTTP/HTML/JSON/RSS nhẹ qua `httpx` + `BeautifulSoup`.
- Không tự chụp hoặc tải screenshot web sản phẩm bằng browser; giữ định dạng 1 tin nhắn Telegram HTML sạch (có thể nâng cấp thêm ảnh OG sau nếu cần).
- Không đổi tên CLI `mlnews digest` hay tách thêm workflow thứ ba; luồng mới thay thế trực tiếp `digest`.

### Anti-Goals (những lỗi biến tính năng thành thất bại dù chạy kỹ thuật không báo lỗi)
- Đăng bài giới thiệu thư viện code, template/starter kit, CLI dev-only, hoặc repo GitHub thuần túy không có sản phẩm chạy thật.
- Đánh dấu toàn bộ 20 ứng viên tải về vào `seen_urls` sau khi mới đăng 1 bài, làm cạn sạch nguồn chỉ sau 1–2 giờ.
- LLM bịa tính năng sản phẩm khi chưa đọc được thông tin từ trang sản phẩm hoặc bị lỗi tiếng Việt không dấu / còn ký tự non-Latin.

---

## 3. Ràng buộc hệ thống
- Tái sử dụng `LLMHub` (Google AI Studio Gemini → NVIDIA/OpenRouter fallback), validator chống non-Latin và chống tiếng Việt không dấu, `TelegramPublisher`, và pattern atomic JSON state của `DigestStateStore`.
- Thời gian chạy 1 job GitHub Actions phải gọn (timeout workflow 10 phút, timeout mỗi HTTP request tải trang sản phẩm ~10–15 giây).
- Tất cả test hiện có và test mới chạy pass offline qua `httpx.MockTransport`, không phụ thuộc mạng thật khi chạy CI test.

---

## 4. Các hướng tiếp cận đã cân nhắc
1. **Hướng 1 (Đã chọn): Nâng cấp trực tiếp bộ `digest` thành Spotlight 1 sản phẩm/giờ + cào thêm trang sản phẩm thật.**
   - Giữ đường dẫn `.github/workflows/digest.yml`, `mlnews digest`, `state/digest_state.json` để kế thừa hạ tầng secret/webhook sẵn có; thay đổi nguồn, bộ lọc non-OSS, cơ chế giữ ứng viên trong state, bước fetch landing page của sản phẩm được chọn, và prompt phân tích sâu.
   - *Đánh đổi:* Tốn thêm 1–2 request HTTP tải landing page trước khi viết bài (chậm hơn vài giây), nhưng nội dung bám sát sản phẩm thật thay vì suy đoán từ 1–2 dòng mô tả.
2. **Hướng 2: Chỉ viết từ tóm tắt ngắn sẵn có trong feed/directory (không tải landing page).**
   - *Bị loại vì:* Nhiều mục trên directory hoặc Show HN chỉ có mô tả 1 câu; không tải trang đích thì LLM không đủ dữ liệu để "đi vào chi tiết hơn".
3. **Hướng 3: Xóa toàn bộ `digest.*` và tạo mới hoàn toàn `spotlight.*` + `spotlight.yml`.**
   - *Bị loại vì:* Đổi tên file workflow sẽ làm hỏng cấu hình trigger từ `cron-job.org` đang trỏ vào `digest.yml` và lặp lại nhiều boilerplate không cần thiết.

---

## 5. Kiến trúc & Luồng xử lý chi tiết

### 5.1. Nguồn dữ liệu sản phẩm chạy thật (`src/mlnews/digest_sources.py`)
Loại bỏ `fetch_github_repos` và các blog tin tức kỹ thuật chung (`bensbites`, `latent.space`, `nathanonn`, `simonwillison`, `thebootstrappedfounder`) khỏi danh sách mặc định để tránh lẫn repo open-source và bài viết tin tức. Thay bằng các nguồn sản phẩm chạy thật:

1. **VibeCodedApps (`https://vibecodedapps.dev/apps.json`):**
   - JSON chuẩn gồm danh sách `apps` (`name`, `url`, `description`, `category`, `link_status`).
   - Chỉ nhận item có `link_status == "live"` và URL không trỏ vào host code/package (`github.com`, `gitlab.com`, `bitbucket.org`, `npmjs.com`, `pypi.org`).
2. **Made with Lovable (`https://madewithlovable.com/projects`):**
   - Đã kiểm chứng HTML trả về SSR đầy đủ (không bị anti-bot chặn). Đọc trang `/projects` (hỗ trợ nhiều trang nếu cần) lấy các link `/projects/<slug>`, tra qua cache `resolved_detail_urls` trong `digest_state.json`; chỉ fetch trang chi tiết cho những slug chưa từng phân giải (tối đa 6–8 trang mới nhất mỗi lượt) để trích xuất link sản phẩm ngoài site (`Visit website`), mô tả, và gắn nhãn công cụ `Lovable`.
3. **Made with Bolt (`https://madewithbolt.com`):**
   - Đã kiểm chứng HTML trả về SSR đầy đủ. Đọc trang chủ lấy các link `/projects/<slug>` (không dùng `/feed` vì chứa blog cũ), dùng chung cache `resolved_detail_urls` và chỉ fetch tối đa 6–8 trang chi tiết mới nhất để lấy link sản phẩm thật, mô tả, và gắn nhãn `Bolt`.
4. **VibbleLaunch (`https://vibblelaunch.com/browse`):**
   - Đã kiểm chứng HTML trả về SSR đầy đủ chứa các link `/app/<slug>`. Đọc `/browse`, dùng chung cache `resolved_detail_urls` để phân giải các slug mới (tối đa 6–8 trang/lượt) lấy link sản phẩm thật và mô tả indie app (Bolt, Lovable, v0, Replit).
5. **Show HN (`https://hn.algolia.com/api/v1/search_by_date`):**
   - Lấy `tags=show_hn` trong 72 giờ gần nhất (`points >= 10`), ưu tiên các bài có nhắc tới công cụ Vibe Coding hoặc AI product (`lovable`, `cursor`, `bolt`, `claude`, `v0`, `replit`) hoặc sản phẩm web/app nói chung, và **loại bỏ** bài không có URL ngoài hoặc có URL trỏ tới `github.com`, `gitlab.com`, `npmjs.com`, `pypi.org`, `arxiv.org`, `news.ycombinator.com`.
6. **RSS Feeds tùy chọn (`DIGEST_RSS_FEEDS`, mặc định để trống `[]`):**
   - *(Quyết định kiến trúc đã kiểm chứng)*: Kiểm tra thực tế cho thấy link chuyển tiếp của `producthunt.com/feed` (`/r/p/...`) trả về `403 Forbidden` và danh sách Product Hunt không chuyên về Vibe Coding. Do đó để danh sách RSS mặc định trống (`[]`) để tập trung 100% vào 4 nguồn Vibe-Coded Apps + Show HN, vẫn giữ biến môi trường `DIGEST_RSS_FEEDS` nếu sau này người dùng muốn cắm thêm RSS feed sản phẩm khác.

*Khả năng chịu lỗi:* Mỗi fetcher lỗi mạng/HTTP/parse sẽ trả danh sách rỗng và ghi log nhẹ để các nguồn còn lại vẫn hoạt động bình thường.

### 5.2. Thứ tự ưu tiên ứng viên & Tránh cạn kho (`digest_sources.py` + `digest.py`)
- Gộp ứng viên từ các nguồn, chuẩn hóa URL (`strip().rstrip("/")`), loại bỏ mọi URL thuộc `seen_urls` và mọi URL thuộc blocklist code/blog host.
- **Thứ tự ưu tiên & Trộn đều nguồn (Source Priority & Round-Robin):**
  1. **Nhóm 1 (4 nguồn chuyên Vibe Coding):** `Made with Lovable`, `Made with Bolt`, `VibbleLaunch`, `VibeCodedApps`. *(Quyết định kiến trúc)*: Để kho `apps.json` (82 app) không chiếm toàn bộ lịch đăng trong nhiều ngày liền và làm lỡ app mới từ Lovable/Bolt/VibbleLaunch, các nguồn Nhóm 1 được **trộn xen kẽ (round-robin)** từng phần tử một trước khi xếp tiếp sang các nhóm sau.
  2. **Nhóm 2:** `Show HN` (xếp theo `score` giảm dần).
  3. **Nhóm 3:** Các RSS feeds cấu hình thêm qua `DIGEST_RSS_FEEDS` (nếu có).
- **Hàng đợi không lãng phí:** Mỗi lần chạy chỉ thử lần lượt tối đa `MAX_CANDIDATES_PER_RUN = 3` ứng viên đứng đầu. Chỉ những URL của ứng viên đã **được thử và bị loại** (link chết / nội dung rỗng / LLM đánh giá `keep=false`) hoặc **được chọn đăng thành công** mới được thêm vào `seen_urls`. Các ứng viên còn lại không bị đánh dấu `seen`.

### 5.3. Tải sâu nội dung trang sản phẩm (`fetch_product_page_context`)
Trước khi gọi `LLMHub` cho một ứng viên:
1. Gửi `GET` tới `candidate.url` (follow redirects, timeout ~10s, giới hạn kích thước đọc để tránh tải file lớn, kiểm tra `Content-Type` là HTML).
2. Trích xuất sạch qua `BeautifulSoup`:
   - `<title>`
   - `<meta name="description">` và `<meta property="og:description">`
   - Văn bản chính từ `<main>` / `<article>` / `<body>` sau khi bỏ `<script>`, `<style>`, `<nav>`, `<footer>`, nén khoảng trắng, cắt tối đa ~3.500–4.000 ký tự.
3. **Xử lý lỗi HTTP, SPA (React/Vite) & non-HTML *(quyết định kiến trúc)*:**
   - **Link chết hoặc không phải HTML (`404`/`410`/DNS error hoặc `Content-Type` không phải `text/html`/`application/xhtml+xml`):** Đánh dấu URL là `seen` ngay để không kẹt hàng đợi ở giờ sau, rồi thử ứng viên tiếp theo.
   - **Trang SPA render phía client (`200 OK` nhưng văn bản trích xuất `< 80` ký tự và không có `meta description`) hoặc chặn bot (`403`/`429`):** Nhiều app Vibe Coding (Lovable/Bolt/v0) chạy client-side SPA. Nếu `candidate.summary` từ showcase/Show HN đủ thông tin (`>= 40` ký tự), **cho phép fallback** sang thông tin từ showcase để LLM phân tích thay vì loại oan; chỉ đánh dấu `seen` (nội dung quá nghèo nàn) nếu cả landing page lẫn `candidate.summary` đều thiếu thông tin.
   - **Lỗi tạm thời (`5xx`, timeout):** Nếu `candidate.summary >= 40` ký tự thì fallback sang showcase; nếu không, bỏ qua lượt này **mà không đánh dấu `seen`** để không xóa nhầm app tốt chỉ vì lỗi mạng tạm thời.

### 5.4. Trạng thái & Kiểm soát nhịp 1 giờ (`state.py`, `models.py`, `digest.py`)
- Cập nhật `DigestState` trong `src/mlnews/models.py`:
  - Thêm `last_digest_at: str = ""` (ISO-8601 UTC timestamp của lần đăng gần nhất). Giữ `last_digest_date: str = ""` (deprecated/optional) để đọc được file `state/digest_state.json` cũ mà không lỗi Pydantic.
  - Thêm `resolved_detail_urls: dict[str, str] = Field(default_factory=dict)` *(quyết định kiến trúc)*: map `showcase_detail_url -> external_product_url` (hoặc `""` nếu trang chi tiết không có link ngoài / chỉ trỏ vào `github.com`), giới hạn tối đa `MAX_DETAIL_CACHE = 500`. Cơ chế này giúp các giờ sau **không tải lại** trang `/projects/<slug>` hay `/app/<slug>` đã đọc và cũng không làm mất các ứng viên chưa tới lượt đăng khi đối chiếu `seen_urls`.
  - Tăng `MAX_DIGEST_SEEN_URLS` lên `1000` để nhớ lịch sử dài hơn ở nhịp 1 bài/giờ (~41 ngày nếu chạy đủ 24 bài/ngày).
- **Guard theo khoảng thời gian (thay cho khóa ngày):**
  - Khi `not force and not dry_run`: nếu `last_digest_at` tồn tại và `now_utc - last_digest_at < 45 phút`, thoát sớm với `skipped_reason = "TOO_SOON"` (0 LLM call). Ngưỡng 45 phút giúp chạy an toàn với lịch 1 giờ dù `cron-job.org` hoặc GitHub Actions có độ trễ vài phút.
- **Lưu state & Biên giao dịch lỗi *(quyết định kiến trúc)*:**
  - Nếu 1 ứng viên pass LLM (`keep=True`) và `TelegramPublisher.publish_html` thành công (không `--dry-run`): cập nhật `last_digest_at = utc_now_iso()`, lưu các URL đã xử lý dứt điểm trong lượt đó (gồm URL đã đăng + các URL bị loại trước nó nếu có) vào `seen_urls` cùng `resolved_detail_urls` mới.
  - Nếu thử tối đa 3 ứng viên mà cả 3 đều bị loại (`keep=False`, dead link `404`, non-HTML, hoặc rỗng thông tin) và không `--dry-run`: lưu các URL bị loại vào `seen_urls` + `resolved_detail_urls` (nhưng **không** cập nhật `last_digest_at`) và trả `skipped_reason = "FILTERED_OUT"`.
  - Nếu `LLMHub` gặp `TransientLLMError` / `ContentLLMError` hoặc `TelegramPublisher` gặp `TransientPublishError` / `PermanentPublishError`: bắt ngoại lệ sạch trong `digest.py`, trả `halted=True` + `halt_reason`; vẫn giữ lại các URL đã bị loại dứt điểm (`404`/`keep=False`) trước bước lỗi (nếu có) cùng `resolved_detail_urls`, nhưng **tuyệt đối không** đánh dấu ứng viên đang lỗi vào `seen_urls` và **không** cập nhật `last_digest_at`.

### 5.5. Prompt & Định dạng bài đăng Telegram (`llm.py`, `publisher.py`)
- Đổi/nâng cấp `LLMHub.summarize_digest` (hoặc giữ tên hàm tương thích + cập nhật prompt) để nhận **1 sản phẩm** kèm ngữ cảnh trang đích (`title`, `url`, `source`, `summary`, `page_title`, `page_description`, `page_excerpt`).
- **Yêu cầu LLM:**
  - Chỉ giữ (`keep: true`) khi đây là **sản phẩm/ứng dụng chạy thật** phục vụ người dùng cuối hoặc doanh nghiệp (SaaS, web app, mobile app, công cụ AI trực tuyến). Trả `keep: false` nếu thực chất là thư viện code, repo GitHub open-source để học code, bài viết blog/tin tức, hoặc landing page rỗng/spam.
  - Viết 1 bài phân tích sâu bằng **tiếng Việt có dấu đầy đủ** (không non-Latin, giữ thuật ngữ tiếng Anh quen thuộc như SaaS, AI Agent, Lovable, Bolt, Cursor, Freemium...), tổng độ dài phần `title_vi` + `body_vi` dưới `3.200` ký tự:
    - `title_vi`: Tên sản phẩm + mô tả ngắn giá trị cốt lõi (không emoji).
    - `body_vi` chia các mục rõ ràng (dùng Markdown `**bold**` và link `[Trải nghiệm sản phẩm](url)`):
      - **Bài toán & Đối tượng:** Sản phẩm giải quyết nỗi đau nào, cho ai?
      - **Tính năng & Cách hoạt động:** Điểm ăn tiền cụ thể dựa trên dữ liệu trang sản phẩm.
      - **Góc độ Vibe Coding & Mô hình giá trị:** Xây dựng bằng công cụ gì (nếu có từ nguồn) hoặc nhận định cách tạo MVP/monetization.
      - **Gợi ý cho builder Việt Nam:** Có thể học hỏi ngách này, bản địa hóa hoặc làm phiên bản cho thị trường VN như thế nào?
      - **Link dùng thử:** `[Trải nghiệm tại đây](exact_url)`
- `format_digest_html`: dùng emoji mặc định `🚀`, footer `#VibeCoding #AIProduct` + nguồn kênh `@AIVN_NEWS` (khi `include_source_link=True`).

### 5.6. Workflow GitHub Actions (`.github/workflows/digest.yml`)
- Giữ nguyên đường dẫn file `.github/workflows/digest.yml`.
- Đổi `name` thành `Hourly Vibe Coding Product Spotlight`.
- Đổi `on.schedule` thành `- cron: '0 * * * *'` (mỗi giờ 1 lần).
- Cập nhật mô tả input `force` thành `Force run even if posted within the last 45 minutes` (default `true` cho `workflow_dispatch`).
- Ghi chú vận hành: Người dùng chỉ cần chỉnh job hiện tại trên `cron-job.org` (nếu đang dùng) sang chạy mỗi 1 giờ gọi vào `digest.yml` mà không cần tạo PAT hay sửa URL mới.

---

## 6. Những phần để lại cho bước lập kế hoạch & triển khai (Left to the Builder)
- Tên hàm helper nội bộ trong `digest_sources.py` (parse `apps.json`, HTML cards của `madewithlovable.com` / `madewithbolt.com` / `vibblelaunch.com`, trích xuất text landing page).
- Thiết kế test cases mock HTTP chi tiết trong `tests/test_digest.py` cho tất cả các nhánh (chọn ưu tiên nguồn, lọc bỏ repo GitHub, cào trang sản phẩm thành công/fallback 403/skip 404, guard 45 phút `TOO_SOON`, chỉ lưu URL đã xử lý vào `seen_urls`).
- Cập nhật `README.md` và reset/giữ hợp lệ `state/digest_state.json` hiện có.
