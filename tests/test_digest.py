from pathlib import Path

from mlnews.config import DEFAULT_DIGEST_RSS_FEEDS, Settings
from mlnews.models import DigestItem
from mlnews.state import DigestStateStore


def test_digest_settings_and_state_store_roundtrip_caps_seen_urls(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DIGEST_RSS_FEEDS", "https://a.example/feed, https://b.example/rss")
    monkeypatch.setenv("DIGEST_STATE_PATH", str(tmp_path / "digest_state.json"))

    settings = Settings.from_env()
    assert len(DEFAULT_DIGEST_RSS_FEEDS) == 5
    assert settings.digest_rss_feeds == ["https://a.example/feed", "https://b.example/rss"]
    assert settings.digest_state_path == tmp_path / "digest_state.json"

    store = DigestStateStore(settings.digest_state_path)
    st = store.load()
    assert st.last_digest_date == ""
    assert st.seen_urls == []

    urls = [f"https://example.com/item-{i}" for i in range(520)]
    store.record_run(st, date_str="2026-12-11", new_urls=urls)
    store.save(st)

    loaded = store.load()
    assert loaded.last_digest_date == "2026-12-11"
    assert len(loaded.seen_urls) == 500
    assert loaded.seen_urls[0] == "https://example.com/item-20"
    assert loaded.seen_urls[-1] == "https://example.com/item-519"

    item = DigestItem(title="Demo", url="https://example.com/1", source="Show HN", score=42)
    assert item.score == 42


def test_digest_sources_parses_hn_github_rss_atom_and_survives_partial_failure():
    import httpx

    from mlnews.digest_sources import collect_digest_candidates

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Ben</title>
      <item>
        <title>Vibe Coding Agent Builder</title>
        <link>https://example.com/rss-1</link>
        <pubDate>Fri, 11 Dec 2026 07:00:00 GMT</pubDate>
        <description>&lt;p&gt;Build apps with &lt;b&gt;Claude&lt;/b&gt; fast.&lt;/p&gt;</description>
      </item>
      <item>
        <title>Already Seen Item</title>
        <link>https://example.com/seen</link>
      </item>
    </channel></rss>"""

    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Simon MCP Tooling</title>
        <link rel="alternate" href="https://example.com/atom-1"/>
        <updated>2026-12-11T06:00:00Z</updated>
        <summary>Lightweight MCP CLI built in Python.</summary>
      </entry>
    </feed>"""

    hn_json = {
        "hits": [
            {
                "objectID": "999",
                "title": "Show HN: VibeDB – Prompt to Postgres",
                "url": "https://vibedb.example",
                "points": 85,
                "created_at": "2026-12-11T05:00:00Z",
                "story_text": "Generate schemas via AI.",
            },
            {
                "objectID": "998",
                "title": "Low score item",
                "url": "https://low.example",
                "points": 3,
                "created_at": "2026-12-11T05:00:00Z",
            },
        ]
    }

    gh_json = {
        "items": [
            {
                "full_name": "acme/vibe-kit",
                "html_url": "https://github.com/acme/vibe-kit",
                "description": "Starter kit for vibe coding agents",
                "stargazers_count": 420,
                "language": "TypeScript",
                "created_at": "2026-12-10T10:00:00Z",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "hn.algolia.com" in url:
            return httpx.Response(200, json=hn_json)
        if "api.github.com" in url:
            return httpx.Response(200, json=gh_json)
        if "broken.example" in url:
            return httpx.Response(500)
        if "atom.example" in url:
            return httpx.Response(200, text=atom_xml)
        return httpx.Response(200, text=rss_xml)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items = collect_digest_candidates(
            client,
            rss_feeds=[
                "https://ok.example/rss",
                "https://broken.example/rss",
                "https://atom.example/feed",
            ],
            seen_urls={"https://example.com/seen"},
            limit=20,
        )

    urls = {item.url for item in items}
    assert "https://vibedb.example" in urls
    assert "https://github.com/acme/vibe-kit" in urls
    assert "https://example.com/rss-1" in urls
    assert "https://example.com/atom-1" in urls
    assert "https://example.com/seen" not in urls
    assert "https://low.example" not in urls


def test_llm_summarize_digest_and_format_digest_html():
    import httpx

    from mlnews.llm import LLMHub
    from mlnews.publisher import TelegramPublisher, format_digest_html

    def handler(request: httpx.Request) -> httpx.Response:
        payload = (
            '{"keep": true, "reason": "ok", "category": "#VibeCoding", '
            '"title_vi": "Tổng hợp ý tưởng AI & Vibe Coding (11/12)", '
            '"body_vi": "1. **VibeDB** — Tạo schema Postgres bằng prompt. '
            '[Xem chi tiết](https://vibedb.example)"}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(
        gemini_api_key="g-key",
        gemini_models=["gemini-3.8-flash"],
        target_channel_id="@AIVN_NEWS",
    )
    items = [DigestItem(title="VibeDB", url="https://vibedb.example", source="Hacker News", score=85)]

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, model = LLMHub(settings, client).summarize_digest(items)

    assert model == "gemini:gemini-3.8-flash"
    html_out = format_digest_html(res, target_channel_id="@AIVN_NEWS", channel_tag="")
    assert "<b>💡 Tổng hợp ý tưởng AI &amp; Vibe Coding (11/12)</b>" in html_out
    assert "<b>VibeDB</b>" in html_out
    assert '<a href="https://vibedb.example">Xem chi tiết</a>' in html_out
    assert "#VibeCoding" in html_out
    assert 'Nguồn: <a href="https://t.me/AIVN_NEWS">@AIVN_NEWS</a>' in html_out

    sent = []

    def tg_handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    settings_pub = Settings(tg_bot_token="tok", target_channel_id="@AIVN_NEWS")
    with httpx.Client(transport=httpx.MockTransport(tg_handler)) as c2:
        TelegramPublisher(settings_pub, c2).publish_html(html_out)
    assert len(sent) == 1 and sent[0].endswith("/sendMessage")


def test_run_digest_respects_same_day_guard_force_and_dry_run(tmp_path: Path):
    from mlnews.digest import run_digest
    from mlnews.models import LLMResult

    store = DigestStateStore(tmp_path / "digest_state.json")
    items = [DigestItem(title="VibeDB", url="https://vibedb.example", source="Hacker News", score=85)]

    class FakeDigestLLM:
        def __init__(self):
            self.calls = 0

        def summarize_digest(self, candidates):
            self.calls += 1
            return (
                LLMResult(
                    keep=True,
                    reason="ok",
                    category="#VibeCoding",
                    title_vi="Ý tưởng AI ngày 11/12",
                    body_vi="1. **VibeDB** — Công cụ AI mới.",
                ),
                "gemini:gemini-3.8-flash",
            )

    class FakePub:
        def __init__(self):
            self.messages = []

        def publish_html(self, html_text):
            self.messages.append(html_text)

    llm = FakeDigestLLM()
    pub = FakePub()

    # Dry-run does not publish or mutate state
    dry_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen: items,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=True,
        today_str="2026-12-11",
    )
    assert dry_summary["published"] is True
    assert pub.messages == []
    assert store.load().last_digest_date == ""

    # Real run publishes and records date + seen_urls
    live_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen: items,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=False,
        today_str="2026-12-11",
    )
    assert live_summary["published"] is True
    assert len(pub.messages) == 1
    st = store.load()
    assert st.last_digest_date == "2026-12-11"
    assert st.seen_urls == ["https://vibedb.example"]

    # Same-day second run without force skips immediately with 0 LLM calls
    calls_before = llm.calls
    skip_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen: items,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=False,
        force=False,
        today_str="2026-12-11",
    )
    assert skip_summary["skipped_reason"] == "ALREADY_PUBLISHED_TODAY"
    assert llm.calls == calls_before

    # Same-day run with force=True executes again
    force_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen: items,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=False,
        force=True,
        today_str="2026-12-11",
    )
    assert force_summary["published"] is True
    assert llm.calls == calls_before + 1


def test_cli_digest_requires_llm_key_and_supports_dry_run_flag(monkeypatch):
    from mlnews.__main__ import main

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert main(["digest", "--dry-run"]) == 2


def test_digest_dedupes_tracking_urls_and_seen_titles_and_targets_top_8(tmp_path: Path):
    import httpx

    from mlnews.digest import run_digest
    from mlnews.digest_sources import collect_digest_candidates
    from mlnews.llm import _DIGEST_PROMPT
    from mlnews.models import LLMResult

    assert "TOP 8" in _DIGEST_PROMPT

    hn_json = {
        "hits": [
            {
                "objectID": "1",
                "title": "VibeDB",
                "url": "https://www.vibedb.example/?utm_source=hn&ref=daily",
                "points": 50,
                "created_at": "2026-12-11T08:00:00Z",
            },
            {
                "objectID": "2",
                "title": "AgentKit Studio!",
                "url": "https://blog.example/agentkit-studio",
                "points": 40,
                "created_at": "2026-12-11T08:00:00Z",
            },
            {
                "objectID": "3",
                "title": "Brand New Tool",
                "url": "https://brandnew.example",
                "points": 30,
                "created_at": "2026-12-11T08:00:00Z",
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "hn.algolia.com" in str(request.url):
            return httpx.Response(200, json=hn_json)
        return httpx.Response(200, json={"items": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items = collect_digest_candidates(
            client,
            rss_feeds=[],
            seen_urls={"https://vibedb.example/"},
            seen_titles={"AgentKit Studio"},
        )

    assert [i.url for i in items] == ["https://brandnew.example"]

    store = DigestStateStore(tmp_path / "digest_state.json")

    class FakeLLM:
        def summarize_digest(self, cands):
            return (
                LLMResult(
                    keep=True,
                    reason="ok",
                    category="#VibeCoding",
                    title_vi="Top 8 ý tưởng",
                    body_vi="1. **Brand New Tool** — Mới.",
                ),
                "gemini:gemini-3.8-flash",
            )

    class FakePub:
        def publish_html(self, html_text):
            pass

    run_digest(
        Settings(),
        fetch_fn=lambda seen_u, seen_t=None: items,
        llm=FakeLLM(),
        publisher=FakePub(),
        store=store,
        today_str="2026-12-11",
    )
    st = store.load()
    assert "https://brandnew.example" in st.seen_urls
    assert "Brand New Tool" in st.seen_titles
