# MLNews

Bot tự động 100% lấy bài từ kênh Telegram `@ai_machinelearning_big_data`, dùng **LLM `:free` trên OpenRouter** để lọc bỏ bài nội địa Nga / quảng cáo và dịch sang tiếng Việt cho cộng đồng AI/ML Việt Nam, rồi tự đăng text/ảnh lên kênh Telegram của bạn qua **GitHub Actions miễn phí**.

- Không cần VPS.
- Không cần tài khoản Telegram cá nhân (`TG_API_ID` / `TG_STRING_SESSION`).
- Có danh sách model `:free` dự phòng tự động chuyển khi gặp `429` hoặc timeout, và cơ chế bỏ qua bài lỗi lặp lại (tối đa 3 lần thử) để pipeline không bị kẹt.

## Cài đặt & chạy trong 5 phút

### 1. Chuẩn bị Telegram Bot & Channel đích
1. Mở [@BotFather](https://t.me/BotFather) → `/newbot` để tạo bot và lấy `TG_BOT_TOKEN`.
2. Tạo một kênh Telegram tiếng Việt của bạn.
3. Vào **Channel Settings → Administrators → Add Admin**, thêm bot vào làm quản trị viên với quyền **Post Messages**.
4. Lấy `TARGET_CHANNEL_ID`: dùng `@ten_kenh` (nếu kênh public) hoặc ID dạng `-100...` (nếu kênh private).

### 2. Lấy API key miễn phí (Google AI Studio + NVIDIA NIM + OpenRouter)
Bot hỗ trợ xoay vòng đa nguồn theo thứ tự ưu tiên **Google AI Studio → NVIDIA NIM → OpenRouter** (chỉ cần có ít nhất 1 key; điền đủ cả 3 để làm hub dự phòng chéo):
1. **Google AI Studio (`GEMINI_API_KEY`) — Khuyên dùng #1:** Vào [aistudio.google.com/apikey](https://aistudio.google.com/apikey) → **Create API key** → chọn project (không cần gắn thẻ thanh toán).
2. **NVIDIA NIM (`NVIDIA_API_KEY`):** Vào [build.nvidia.com](https://build.nvidia.com/) → đăng nhập tài khoản NVIDIA Developer → chọn một model bất kỳ → **Get API Key** → **Generate Key**.
3. **OpenRouter (`OPENROUTER_API_KEY` — dự phòng):** Tạo API key tại [openrouter.ai](https://openrouter.ai/).

### 3. Đưa code lên GitHub & cấu hình Actions
Push thư mục `MLNews` lên repo GitHub của bạn, sau đó vào **Settings → Secrets and variables → Actions**:

| Loại | Tên | Giá trị |
| :--- | :--- | :--- |
| **Secret** | `GEMINI_API_KEY` | API key từ Google AI Studio *(ưu tiên #1)* |
| **Secret** | `NVIDIA_API_KEY` | API key từ NVIDIA NIM (`nvapi-...`) *(ưu tiên #2)* |
| **Secret** | `OPENROUTER_API_KEY` | API key OpenRouter *(dự phòng #3)* |
| **Secret** | `TG_BOT_TOKEN` | Token bot từ `@BotFather` |
| **Variable** | `TARGET_CHANNEL_ID` | `@ten_kenh` hoặc `-100...` |
| **Variable** *(tùy chọn)* | `CHANNEL_TAG` | `@ten_kenh` hoặc tên hiển thị ở dòng `Nguồn:` (tự lấy `TARGET_CHANNEL_ID` nếu là `@...`) |
| **Variable** *(tùy chọn)* | `GEMINI_MODELS` / `NVIDIA_MODELS` / `OPENROUTER_MODELS` | Tùy chỉnh danh sách model cho từng nguồn, phân tách bằng dấu phẩy |
| **Variable** *(tùy chọn)* | `DIGEST_RSS_FEEDS` | Danh sách RSS/Atom bổ sung cho luồng spotlight sản phẩm Vibe Coding (mặc định để trống) |
| **Variable** *(tùy chọn)* | `INCLUDE_SOURCE_LINK` | `true` (mặc định) hoặc `false` |

> Đảm bảo repo bật quyền ghi cho workflow tại **Settings → Actions → General → Workflow permissions → Read and write permissions** để Actions tự lưu `state/state.json`.

### 4. Khởi chạy
1. Lần đầu chạy (khi `state/state.json` có `"last_post_id": 0`), vào tab **Actions → MLNews Auto → Run workflow**:
   - Để `dry_run = true`, `init_count = 3` nếu muốn xem thử bản lọc + dịch trong log mà chưa đăng.
   - Để `dry_run = false`, `init_count = 0` để bot tự động đặt mốc tại bài mới nhất hiện tại (không xả bài cũ). Sau đó lịch `3,18,33,48 * * * *` (15 phút/lần, tránh phút `:00`/`:30` cao điểm) sẽ tự động xử lý mọi bài mới. *(Lưu ý: cron miễn phí của GitHub Actions có thể trễ/bỏ lượt hoặc mất tới 24h đầu để kích hoạt trên repo mới.)*
2. **Phân tích Sản phẩm Vibe Coding mỗi giờ (`Hourly Vibe Coding Product Spotlight`):**
   - Tự động chạy **1 lần mỗi 1 giờ (`0 * * * *`)**, chọn **1 sản phẩm chạy thật** (không lấy repo open-source) từ các nguồn `vibecodedapps.dev`, `madewithlovable.com`, `madewithbolt.com`, `vibblelaunch.com` và `Show HN`, cào thêm nội dung landing page của sản phẩm đó rồi phân tích chi tiết bằng tiếng Việt đăng lên cùng kênh.
   - Nếu đang dùng `cron-job.org`, giữ nguyên URL trigger tới `digest.yml` và chỉ cần đổi chu kỳ sang mỗi **1 giờ**.
   - Có thể bấm **Actions → Hourly Vibe Coding Product Spotlight → Run workflow** để chạy thử bất kỳ lúc nào (`dry_run = true/false`, `force = true`).

## Chạy thử local

```powershell
cd C:\Users\a\Desktop\Project\MLNews
Copy-Item .env.example .env
# Điền OPENROUTER_API_KEY, TG_BOT_TOKEN, TARGET_CHANNEL_ID vào .env

..\.tools\python\python.exe -m mlnews --dry-run --init-count 3
..\.tools\python\python.exe -m pytest -v
..\.tools\python\python.exe -m ruff check .
```
