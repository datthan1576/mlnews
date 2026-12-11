import httpx

from mlnews.scraper import fetch_posts_after, parse_channel_html

SAMPLE_HTML = """
<div class="tgme_widget_message" data-post="ai_machinelearning_big_data/100">
  <div class="tgme_widget_message_service_date">December 10</div>
</div>
<div class="tgme_widget_message" data-post="ai_machinelearning_big_data/101">
  <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.example/1.jpg')"></a>
  <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.example/2.jpg')"></a>
  <div class="tgme_widget_message_text">Новый релиз
    <a href="https://arxiv.org/abs/2612.0001">paper</a><br/>Детали тут</div>
  <time datetime="2026-12-10T08:00:00+00:00"></time>
</div>
<div class="tgme_widget_message" data-post="ai_machinelearning_big_data/102">
  <div class="tgme_widget_message_video_player"></div>
  <time datetime="2026-12-10T09:00:00+00:00"></time>
</div>
"""


def test_parse_channel_html_extracts_hidden_links_album_and_skips_empty_or_service():
    posts = parse_channel_html(SAMPLE_HTML, "ai_machinelearning_big_data")
    assert len(posts) == 1
    p = posts[0]
    assert p.post_id == 101
    assert p.url == "https://t.me/ai_machinelearning_big_data/101"
    assert "https://arxiv.org/abs/2612.0001" in p.text
    assert "\n" in p.text
    assert p.photo_urls == ["https://cdn.example/1.jpg", "https://cdn.example/2.jpg"]


def test_fetch_posts_after_paginates_before_and_sorts_ascending():
    page1 = (
        '<div class="tgme_widget_message" data-post="ch/15">'
        '<div class="tgme_widget_message_text">P15</div>'
        '<time datetime="2026-12-10T10:00:00+00:00"></time></div>'
    )
    page2 = (
        '<div class="tgme_widget_message" data-post="ch/12">'
        '<div class="tgme_widget_message_text">P12</div>'
        '<time datetime="2026-12-10T09:00:00+00:00"></time></div>'
    )
    seen_urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "before=15" in str(request.url):
            return httpx.Response(200, text=page2)
        return httpx.Response(200, text=page1)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        posts = fetch_posts_after(client, "ch", last_post_id=10, max_pages=2)

    assert [p.post_id for p in posts] == [12, 15]
    assert any("before=15" in u for u in seen_urls)


def test_parse_channel_html_preserves_bold_and_code_formatting():
    html = (
        '<div class="tgme_widget_message" data-post="ch/200">'
        '<div class="tgme_widget_message_text">'
        "<b>Apple</b>: dùng <code>model_v1</code> &amp; <strong>OpenAI</strong>"
        "</div>"
        '<time datetime="2026-12-10T10:00:00+00:00"></time>'
        "</div>"
    )
    posts = parse_channel_html(html, "ch")
    assert len(posts) == 1
    assert "**Apple**" in posts[0].text
    assert "`model_v1`" in posts[0].text
    assert "**OpenAI**" in posts[0].text


def test_parse_channel_html_does_not_bold_emoji_tags():
    html = (
        '<div class="tgme_widget_message" data-post="ch/201">'
        '<div class="tgme_widget_message_text">'
        '<i class="emoji"><b>🔥</b></i> <b>Google</b> phát hành'
        "</div>"
        '<time datetime="2026-12-11T01:00:00+00:00"></time>'
        "</div>"
    )
    posts = parse_channel_html(html, "ch")
    assert len(posts) == 1
    assert "**🔥**" not in posts[0].text
    assert "🔥 **Google**" in posts[0].text
