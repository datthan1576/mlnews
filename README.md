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

### 2. Lấy API key miễn phí trên OpenRouter
1. Đăng ký/đăng nhập tại [openrouter.ai](https://openrouter.ai/) và tạo API key (`OPENROUTER_API_KEY`).
2. Bot mặc định xoay vòng qua các model `:free` (có thể tùy chỉnh bằng `OPENROUTER_MODELS`).

### 3. Đưa code lên GitHub & cấu hình Actions
Push thư mục `MLNews` lên repo GitHub của bạn, sau đó vào **Settings → Secrets and variables → Actions**:

| Loại | Tên | Giá trị |
| :--- | :--- | :--- |
| **Secret** | `OPENROUTER_API_KEY` | API key OpenRouter |
| **Secret** | `TG_BOT_TOKEN` | Token bot từ `@BotFather` |
| **Variable** | `TARGET_CHANNEL_ID` | `@ten_kenh` hoặc `-100...` |
| **Variable** *(tùy chọn)* | `CHANNEL_TAG` | `@ten_kenh` hoặc tên hiển thị ở dòng `Nguồn:` (tự lấy `TARGET_CHANNEL_ID` nếu là `@...`) |
| **Variable** *(tùy chọn)* | `OPENROUTER_MODELS` | Danh sách model `:free`, phân tách bằng dấu phẩy |
| **Variable** *(tùy chọn)* | `INCLUDE_SOURCE_LINK` | `true` (mặc định) hoặc `false` |

> Đảm bảo repo bật quyền ghi cho workflow tại **Settings → Actions → General → Workflow permissions → Read and write permissions** để Actions tự lưu `state/state.json`.

### 4. Khởi chạy
1. Lần đầu chạy (khi `state/state.json` có `"last_post_id": 0`), vào tab **Actions → MLNews Auto → Run workflow**:
   - Để `dry_run = true`, `init_count = 3` nếu muốn xem thử bản lọc + dịch trong log mà chưa đăng.
   - Để `dry_run = false`, `init_count = 0` để bot tự động đặt mốc tại bài mới nhất hiện tại (không xả bài cũ). Sau đó lịch `3,18,33,48 * * * *` (15 phút/lần, tránh phút `:00`/`:30` cao điểm) sẽ tự động xử lý mọi bài mới. *(Lưu ý: cron miễn phí của GitHub Actions có thể trễ/bỏ lượt hoặc mất tới 24h đầu để kích hoạt trên repo mới.)*

## Chạy thử local

```powershell
cd C:\Users\a\Desktop\Project\MLNews
Copy-Item .env.example .env
# Điền OPENROUTER_API_KEY, TG_BOT_TOKEN, TARGET_CHANNEL_ID vào .env

..\.tools\python\python.exe -m mlnews --dry-run --init-count 3
..\.tools\python\python.exe -m pytest -v
..\.tools\python\python.exe -m ruff check .
```
