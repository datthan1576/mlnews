import httpx
import pytest

from mlnews.config import Settings
from mlnews.models import LLMResult, SourcePost
from mlnews.publisher import (
    PermanentPublishError,
    TelegramPublisher,
    TransientPublishError,
    format_post_html,
    split_text_chunks,
)


def _res(title="Tiêu đề <AI> & ML", body="Chi tiết O(n) < O(n^2) tại https://github.com/a/b"):
    return LLMResult(keep=True, reason="ok", category="#LLM", title_vi=title, body_vi=body)


def _post(photos=()):
    return SourcePost(
        post_id=5,
        url="https://t.me/ch/5",
        published_at="2026-12-10T08:00:00+00:00",
        text="raw",
        photo_urls=list(photos),
    )


def test_format_post_html_uses_own_channel_and_strips_old_channel_links():
    res = _res(
        body=(
            "Chi tiết O(n) < O(n^2) tại https://github.com/a/b\n"
            "Theo dõi @ai_machinelearning_big_data https://t.me/ai_machinelearning_big_data/99"
        )
    )
    out = format_post_html(
        res,
        _post(),
        include_source_link=True,
        target_channel_id="@vn_ai_news",
        source_channel="ai_machinelearning_big_data",
    )
    assert "<b>🧠 Tiêu đề &lt;AI&gt; &amp; ML</b>" in out
    assert "O(n) &lt; O(n^2)" in out
    assert "https://github.com/a/b" in out
    assert "#LLM" in out
    assert "https://t.me/ch/5" not in out
    assert "ai_machinelearning_big_data" not in out
    assert 'Nguồn: <a href="https://t.me/vn_ai_news">@vn_ai_news</a>' in out


def test_format_post_html_uses_channel_tag_when_target_is_numeric():
    out = format_post_html(
        _res(),
        _post(),
        include_source_link=True,
        target_channel_id="-1001234567890",
        channel_tag="@my_vn_channel",
    )
    assert "https://t.me/ch/5" not in out
    assert 'Nguồn: <a href="https://t.me/my_vn_channel">@my_vn_channel</a>' in out


def test_split_text_chunks_respects_limit():
    long_text = "\n\n".join(["Đoạn " + ("a" * 500) for _ in range(12)])
    chunks = split_text_chunks(long_text, limit=4096)
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)


def test_publish_long_caption_with_photo_splits_into_photo_then_message():
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "cdn.example" in url:
            return httpx.Response(200, content=b"\xff\xd8\xffFAKEJPG")
        methods.append(url.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")
    long_body = "Nội dung rất dài. " * 100
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramPublisher(settings, client).publish(
            _res(body=long_body), _post(photos=["https://cdn.example/1.jpg"])
        )

    assert methods == ["sendPhoto", "sendMessage"]


def test_publish_falls_back_to_text_when_photo_download_fails():
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "cdn.example" in url:
            return httpx.Response(404)
        methods.append(url.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramPublisher(settings, client).publish(_res(), _post(photos=["https://cdn.example/1.jpg"]))

    assert methods == ["sendMessage"]


def test_publish_maps_429_to_transient_and_400_to_permanent():
    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")

    with httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(429, json={"ok": False, "error_code": 429}))
    ) as c1:
        with pytest.raises(TransientPublishError):
            TelegramPublisher(settings, c1).publish(_res(), _post())

    with httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"ok": False, "error_code": 400}))
    ) as c2:
        with pytest.raises(PermanentPublishError):
            TelegramPublisher(settings, c2).publish(_res(), _post())


def test_publish_raises_runtime_error_on_401_and_403():
    settings = Settings(tg_bot_token="bad", target_channel_id="@vn")

    for code in (401, 403):
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda r, c=code: httpx.Response(c, json={"ok": False, "error_code": c})
            )
        ) as client:
            with pytest.raises(RuntimeError):
                TelegramPublisher(settings, client).publish(_res(), _post())


def test_format_post_html_converts_markdown_bold_code_links_and_escapes_html():
    res = _res(
        title="**Apple** & <AI>",
        body=(
            "• **Apple**: Dự án `flash_palazzo` giá < 1000 & xem [bài gốc](https://bloomberg.com/a)\n"
            "* **Google**: Ra mắt *Gemini* với 2 * 3 = 6"
        ),
    )
    out = format_post_html(res, _post(), include_source_link=True, target_channel_id="@vn_ai_news")
    assert "<b>🧠 Apple &amp; &lt;AI&gt;</b>" in out
    assert "**" not in out
    assert "<b>Apple</b>" in out
    assert "<code>flash_palazzo</code>" in out
    assert "giá &lt; 1000 &amp;" in out
    assert '<a href="https://bloomberg.com/a">bài gốc</a>' in out
    assert "• <b>Google</b>" in out
    assert "<i>Gemini</i>" in out
    assert "2 * 3 = 6" in out


def test_format_post_html_prepends_category_emoji_without_doubling():
    out_ai = format_post_html(
        LLMResult(keep=True, reason="ok", category="#AI", title_vi="Tin AI", body_vi="Nội dung"),
        _post(),
    )
    assert "<b>🤖 Tin AI</b>" in out_ai

    out_paper = format_post_html(
        LLMResult(keep=True, reason="ok", category="#Paper", title_vi="Paper mới", body_vi="Nội dung"),
        _post(),
    )
    assert "<b>📄 Paper mới</b>" in out_paper

    out_existing = format_post_html(
        LLMResult(keep=True, reason="ok", category="#AI", title_vi="⚡ Tin nhanh", body_vi="Nội dung"),
        _post(),
    )
    assert "<b>⚡ Tin nhanh</b>" in out_existing
    assert "🤖" not in out_existing


def test_markdown_to_html_handles_single_char_bold_followed_by_bold_and_title_stray_asterisks():
    from mlnews.publisher import _markdown_to_telegram_html, _prepare_title

    rendered = _markdown_to_telegram_html("**🔥** **Google phát hành hai mô hình mới**")
    assert rendered == "<b>🔥</b> <b>Google phát hành hai mô hình mới</b>"

    rendered_ab = _markdown_to_telegram_html("**A** **B**")
    assert rendered_ab == "<b>A</b> <b>B</b>"

    title = _prepare_title("**🔥** Google **Gemini** mới**", "#AI", "x")
    assert "**" not in title
    assert title == "🔥 Google Gemini mới"


def test_telegram_plain_length_allows_single_photo_when_only_html_tags_push_over_1024():
    from mlnews.publisher import telegram_plain_length

    methods = []
    # Plain text is well under 1024 chars, while raw HTML with long URL exceeds 1024.
    long_url = "https://example.com/" + ("path/" * 200)
    body = f"Tóm tắt ngắn gọn. [Xem chi tiết]({long_url})"
    res = _res(title="Tin AI", body=body)
    post = _post(photos=["https://cdn.example/1.jpg"])

    full_html = format_post_html(res, post, include_source_link=True, target_channel_id="@vn")
    assert len(full_html) > 1024
    assert telegram_plain_length(full_html) < 400

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "cdn.example" in url:
            return httpx.Response(200, content=b"\xff\xd8\xffFAKEJPG")
        methods.append(url.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramPublisher(settings, client).publish(res, post)

    assert methods == ["sendPhoto"]


def test_publish_long_caption_fallback_omits_duplicate_title_on_photo():
    captured_captions = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "cdn.example" in url:
            return httpx.Response(200, content=b"\xff\xd8\xffFAKEJPG")
        if url.endswith("/sendPhoto"):
            body_text = request.content.decode("utf-8", errors="ignore")
            captured_captions.append(body_text)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")
    long_body = "Nội dung rất dài. " * 100
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramPublisher(settings, client).publish(
            _res(title="Tiêu đề duy nhất", body=long_body),
            _post(photos=["https://cdn.example/1.jpg"]),
        )

    assert len(captured_captions) == 1
    assert "Tiêu đề duy nhất" not in captured_captions[0]


def test_localize_russian_url_prefers_vi_vn_then_neutral_and_skips_homepage_redirect():
    from mlnews.publisher import localize_russian_url

    # 1. Prefers /vi-VN/ when 200 OK
    def h1(request: httpx.Request) -> httpx.Response:
        if "/vi-VN/index/astra" in str(request.url):
            return httpx.Response(200)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(h1)) as c1:
        assert (
            localize_russian_url("https://openai.com/ru-RU/index/astra/", c1)
            == "https://openai.com/vi-VN/index/astra/"
        )

    # 2. Falls back to neutral URL when /vi-VN/ 404s or redirects to homepage "/"
    def h2(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/vi-VN/" in url:
            return httpx.Response(302, headers={"Location": "https://example.com/"})
        if url == "https://example.com/":
            return httpx.Response(200)
        if url == "https://example.com/blog/ai":
            return httpx.Response(200)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(h2)) as c2:
        assert (
            localize_russian_url("https://example.com/ru-RU/blog/ai", c2)
            == "https://example.com/blog/ai"
        )

    # 3. Query param ?hl=ru -> ?hl=vi
    def h3(request: httpx.Request) -> httpx.Response:
        if "hl=vi" in str(request.url):
            return httpx.Response(200)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(h3)) as c3:
        assert (
            localize_russian_url("https://blog.google/ai/?hl=ru", c3)
            == "https://blog.google/ai/?hl=vi"
        )

    # 4. Non-Russian URL makes zero HTTP requests
    calls = 0

    def h4(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(h4)) as c4:
        assert localize_russian_url("https://github.com/a/b", c4) == "https://github.com/a/b"
    assert calls == 0


def test_publish_localizes_ru_ru_url_before_sending_to_telegram():
    sent_bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "openai.com/vi-VN/" in url:
            return httpx.Response(200)
        if url.endswith("/sendMessage"):
            sent_bodies.append(request.content.decode("utf-8"))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        return httpx.Response(404)

    settings = Settings(tg_bot_token="tok", target_channel_id="@vn")
    res = _res(body="Chi tiết: https://openai.com/ru-RU/index/introducing-gpt-6-3-astra/")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramPublisher(settings, client).publish(res, _post())

    assert len(sent_bodies) == 1
    assert "https://openai.com/vi-VN/index/introducing-gpt-6-3-astra/" in sent_bodies[0]
    assert "/ru-RU/" not in sent_bodies[0]
