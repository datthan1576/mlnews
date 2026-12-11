# MLNews Daily Digest — Thiết kế Bản tin Ý tưởng Sản phẩm AI & Vibe Coding

## 1. Mục tiêu
Bổ sung luồng **Daily Digest** chạy **1 lần/ngày lúc 08:00 sáng giờ Việt Nam (`01:00 UTC`)** (và hỗ trợ kích hoạt tay qua `workflow_dispatch` để test), gộp **4–6 ý tưởng sản phẩm AI & Vibe Coding** chất lượng nhất thành **1 bài tổng hợp tiếng Việt** đăng chung lên kênh `@AIVN_NEWS`.

## 2. Phạm vi & Ràng buộc
- **Không ảnh hưởng luồng 15 phút hiện tại:** Tách riêng file workflow (`.github/workflows/digest.yml`), CLI (`python -m mlnews digest`), và file state (`state/digest_state.json`).
- **Tái sử dụng hạ tầng sẵn có:** Dùng chung `LLMHub` (Google AI Studio Gemini → OpenRouter fallback), `has_non_latin` / `has_vietnamese_diacritics`, và `TelegramPublisher` (`sendMessage`, safe HTML, `401`/`403` fail-loudly).
- **Chống trùng ý tưởng:** `state/digest_state.json` lưu `last_digest_date` (`YYYY-MM-DD` theo giờ VN `UTC+7`, trừ khi chạy tay với `--force`) và tối đa 300 URL gần nhất (`seen_urls`) để không lặp lại bài đã đăng giữa các ngày.
- **Độ dài bài tổng hợp:** 1 tin nhắn Telegram duy nhất (tối đa 4.096 ký tự, không ảnh; nếu hiếm khi vượt 4.096 sẽ tách gọn theo mục).

## 3. Nguồn dữ liệu đã kiểm chứng (Miễn phí, không cần thêm API key)
1. **Hacker News Algolia API (`hn.algolia.com/api/v1/search_by_date`):**
   - `tags=show_hn` (`points >= 15`) trong 36 giờ gần nhất.
   - Từ khóa `"vibe coding"`, `"ai agent"`, `"claude code"`, `"cursor"` (`tags=story`, `points >= 15`).
2. **GitHub Search API (`api.github.com/search/repositories`):**
   - Repo tạo mới trong 14 ngày gần nhất theo chủ đề AI agent / MCP / Vibe Coding (`stars >= 50`), xếp theo sao giảm dần.
3. **RSS / Atom Feeds (đã kiểm tra trả `HTTP 200`, cấu hình mặc định và cho phép override qua `DIGEST_RSS_FEEDS`):**
   - `https://www.bensbites.com/feed` (Ben's Bites)
   - `https://www.latent.space/feed` (Latent Space)
   - `https://nathanonn.com/feed/` (The Art of Vibe Coding)
   - `https://simonwillison.net/atom/everything/` (Simon Willison)
   - `https://thebootstrappedfounder.com/feed/` (The Bootstrapped Founder)

*(Nếu 1 nguồn tạm lỗi mạng/timeout, bỏ qua nguồn đó và vẫn tiếp tục tổng hợp từ các nguồn còn lại; chỉ dừng nếu không lấy được ứng viên mới nào từ tất cả nguồn.)*

## 4. Quy trình xử lý (`python -m mlnews digest`)
1. Đọc `state/digest_state.json`. Nếu `last_digest_date == hôm nay (UTC+7)` và không có `--force` và không phải `--dry-run` → thoát sớm (0 LLM call).
2. Thu thập ứng viên từ HN + GitHub + RSS, chuẩn hóa về `DigestItem(title, url, source, published_at, summary, score)`, loại bỏ các URL đã nằm trong `seen_urls`, và lấy tối đa ~20 ứng viên nổi bật nhất đưa vào `LLMHub`.
3. Gọi `LLMHub` 1 lần để:
   - Chọn **4–6 ý tưởng sản phẩm AI / Vibe Coding thực tế, sáng tạo nhất** (bỏ tin chính trị/ồn ào không phải sản phẩm/ý tưởng).
   - Viết thành **1 bản tin tổng hợp tiếng Việt có dấu đầy đủ** (không non-Latin), mỗi mục trình bày ngắn gọn:
     - `💡` **Tên sản phẩm / Ý tưởng** — Giải quyết vấn đề gì?
     - ⚙️ **Cách làm / Stack** (AI model, agent, Vibe Coding tool nếu có)
     - 🔗 Link gốc (`[Xem chi tiết](url)`)
4. Chuyển Markdown → Telegram HTML an toàn, gắn tiêu đề `💡 Daily AI Ideas & Vibe Coding (DD/MM)` + footer `#AI #VibeCoding #Ideas | Nguồn: @AIVN_NEWS` và gửi lên kênh qua `TelegramPublisher` (hoặc in preview nếu `--dry-run`).
5. Nếu không phải `--dry-run`: cập nhật `last_digest_date` + `seen_urls` vào `state/digest_state.json` và commit trong `.github/workflows/digest.yml`.

## 5. Lịch chạy & Cách test (`.github/workflows/digest.yml`)
- `schedule`: `cron: '0 1 * * *'` (`08:00` sáng giờ Việt Nam `UTC+7`).
- `workflow_dispatch`: input `dry_run` (default `false`), `force` (default `true` khi bấm chạy tay để test được nhiều lần trong ngày mà không bị chặn bởi `last_digest_date`).
- Nếu cần đảm bảo 08:00 sáng chuẩn từng phút, có thể gắn thêm 1 job `1 lần/ngày lúc 08:00` trên `cron-job.org` trỏ vào `.../workflows/digest.yml/dispatches`.
