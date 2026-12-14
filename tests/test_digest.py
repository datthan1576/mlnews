from datetime import UTC, datetime, timedelta
from pathlib import Path

from mlnews.config import DEFAULT_DIGEST_RSS_FEEDS, Settings
from mlnews.models import DigestItem, ProductPageContext
from mlnews.state import DigestStateStore


def test_digest_settings_and_state_store_roundtrip_caps_and_interval(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DIGEST_RSS_FEEDS", "https://a.example/feed, https://b.example/rss")
    monkeypatch.setenv("DIGEST_STATE_PATH", str(tmp_path / "digest_state.json"))

    settings = Settings.from_env()
    assert DEFAULT_DIGEST_RSS_FEEDS == []
    assert settings.digest_rss_feeds == ["https://a.example/feed", "https://b.example/rss"]
    assert settings.digest_state_path == tmp_path / "digest_state.json"

    store = DigestStateStore(settings.digest_state_path)
    # Backward compatibility with legacy state missing last_digest_at/resolved_detail_urls
    settings.digest_state_path.write_text(
        '{"last_digest_date": "2026-12-12", "seen_urls": ["https://old.example"]}',
        encoding="utf-8",
    )
    st = store.load()
    assert st.last_digest_at == ""
    assert store.is_too_soon(st, min_interval_minutes=45) is False

    # Rejected-only run updates seen_urls & resolved_detail_urls without touching last_digest_at
    details = {f"https://dir.example/p/{i}": f"https://app{i}.example" for i in range(520)}
    urls = [f"https://example.com/item-{i}" for i in range(1020)]
    store.record_run(st, rejected_urls=urls, resolved_details=details)
    assert st.last_digest_at == ""
    assert len(st.seen_urls) == 1000
    assert st.seen_urls[0] == "https://example.com/item-20"
    assert st.seen_urls[-1] == "https://example.com/item-1019"
    assert len(st.resolved_detail_urls) == 500
    assert "https://dir.example/p/19" not in st.resolved_detail_urls
    assert "https://dir.example/p/519" in st.resolved_detail_urls

    # Published run updates last_digest_at and enforces 45-minute guard
    now = datetime(2026, 12, 14, 7, 30, tzinfo=UTC)
    store.record_run(
        st,
        published_url="https://chosen.example",
        published_at="2026-12-14T07:00:00+00:00",
    )
    store.save(st)

    loaded = store.load()
    assert loaded.last_digest_at == "2026-12-14T07:00:00+00:00"
    assert "https://chosen.example" in loaded.seen_urls
    assert store.is_too_soon(loaded, now=now, min_interval_minutes=45) is True
    assert store.is_too_soon(loaded, now=now + timedelta(minutes=20), min_interval_minutes=45) is False

    item = DigestItem(
        title="Demo", url="https://example.com/1", source="Made with Lovable", score=42, tool_hint="Lovable"
    )
    ctx = ProductPageContext(status="ok", page_title="Demo")
    assert item.tool_hint == "Lovable"
    assert ctx.status == "ok"


def test_is_product_url_and_digest_sources_live_vibe_products_round_robin():
    import httpx

    from mlnews.digest_sources import collect_digest_candidates, is_product_url

    assert is_product_url("https://prilo.ai/") is True
    assert is_product_url("https://github.com/acme/repo") is False
    assert is_product_url("https://gitlab.com/acme/repo") is False
    assert is_product_url("https://npmjs.com/package/foo") is False
    assert is_product_url("https://pypi.org/project/bar") is False
    assert is_product_url("https://news.ycombinator.com/item?id=1") is False

    apps_json = {
        "apps": [
            {
                "name": "Capybara Delivery",
                "url": "https://capybara.example",
                "description": "Cozy delivery game built with Claude Code.",
                "category": "games",
                "link_status": "live",
            },
            {
                "name": "OSS Script",
                "url": "https://github.com/jimlawruk/aldi-prices",
                "description": "Open source scraper.",
                "link_status": "live",
            },
            {
                "name": "Dead App",
                "url": "https://dead-app.example",
                "description": "Offline app.",
                "link_status": "dead",
            },
        ]
    }

    lovable_list = """<html><body>
      <a href="/projects/lov-fresh">Lov Fresh</a>
      <a href="/projects/lov-cached">Lov Cached</a>
      <a href="/projects/lov-negative">Lov Neg</a>
    </body></html>"""
    lovable_detail_fresh = """<html><head>
      <title>Lov Fresh | Made with Lovable</title>
      <meta name="description" content="AI invoice tracker for freelancers built with Lovable.">
    </head><body>
      <a href="https://lovable.dev/?via=x">Built with Lovable</a>
      <a href="https://lovfresh.example/">Visit website</a>
    </body></html>"""

    bolt_list = """<html><body>
      <a href="/projects/prilo">Prilo</a>
    </body></html>"""
    bolt_detail = """<html><head>
      <title>Prilo | Made with Bolt</title>
      <meta name="description" content="Automated client onboarding portal made with Bolt.">
    </head><body>
      <a href="https://prilo.example/">Visit website</a>
    </body></html>"""

    vibble_detail = """<html><head>
      <title>Experi - VibbleLaunch</title>
      <meta name="description" content="Interactive experiment planner built with v0.">
    </head><body>
      <a href="https://experi.example/">Launch App</a>
    </body></html>"""

    hn_json = {
        "hits": [
            {
                "objectID": "999",
                "title": "Show HN: ShootSaaS – AI photo studio",
                "url": "https://shootsaas.example",
                "points": 85,
                "created_at": "2026-12-11T05:00:00Z",
                "story_text": "Built with Cursor and Claude for ecommerce sellers.",
            },
            {
                "objectID": "997",
                "title": "Show HN: OpenSourceCLI",
                "url": "https://github.com/acme/cli",
                "points": 120,
                "created_at": "2026-12-11T05:00:00Z",
            },
            {
                "objectID": "998",
                "title": "Show HN: Low score",
                "url": "https://low.example",
                "points": 3,
                "created_at": "2026-12-11T05:00:00Z",
            },
        ]
    }

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>ExtraFeed</title>
      <item>
        <title>Extra SaaS</title>
        <link>https://extrasaas.example</link>
        <description>Optional RSS SaaS product.</description>
      </item>
    </channel></rss>"""

    fetched_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        fetched_urls.append(url)
        if url == "https://vibecodedapps.dev/apps.json":
            return httpx.Response(200, json=apps_json)
        if url == "https://madewithlovable.com/projects":
            return httpx.Response(200, text=lovable_list)
        if url == "https://madewithlovable.com/projects/lov-fresh":
            return httpx.Response(200, text=lovable_detail_fresh)
        if url == "https://madewithbolt.com":
            return httpx.Response(200, text=bolt_list)
        if url == "https://madewithbolt.com/projects/prilo":
            return httpx.Response(200, text=bolt_detail)
        if url == "https://vibblelaunch.com/browse":
            return httpx.Response(500)
        if "hn.algolia.com" in url:
            return httpx.Response(200, json=hn_json)
        if "broken.example" in url:
            return httpx.Response(500)
        if url == "https://ok.example/rss":
            return httpx.Response(200, text=rss_xml)
        if "lov-cached" in url or "lov-negative" in url:
            raise AssertionError(f"Should not refetch cached detail URL: {url}")
        return httpx.Response(404)

    resolved_cache = {
        "https://madewithlovable.com/projects/lov-cached": "https://lovcached.example",
        "https://madewithlovable.com/projects/lov-negative": "",
        "https://vibblelaunch.com/app/experi": "https://experi.example",
    }

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items, new_resolved = collect_digest_candidates(
            client,
            rss_feeds=["https://ok.example/rss", "https://broken.example/rss"],
            seen_urls={"https://lovcached.example"},
            resolved_cache=resolved_cache,
            limit=20,
        )
        # Direct VibbleLaunch test when healthy
        from mlnews.digest_sources import fetch_showcase_projects

        vibble_list = '<html><body><a href="/app/experi">Experi</a></body></html>'

        def vibble_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == "https://vibblelaunch.com/browse":
                return httpx.Response(200, text=vibble_list)
            if u == "https://vibblelaunch.com/app/experi":
                return httpx.Response(200, text=vibble_detail)
            return httpx.Response(404)

        with httpx.Client(transport=httpx.MockTransport(vibble_handler)) as c_vib:
            vib_items, vib_resolved = fetch_showcase_projects(
                c_vib,
                list_url="https://vibblelaunch.com/browse",
                detail_prefix="/app/",
                source_name="VibbleLaunch",
                tool_hint="VibbleLaunch",
                resolved_cache={},
            )

    assert len(vib_items) == 1
    assert vib_items[0].url == "https://experi.example/"
    assert vib_resolved["https://vibblelaunch.com/app/experi"] == "https://experi.example/"

    urls = [item.url for item in items]
    # Round-robin Tier 1 (Lovable, Bolt, VibeCodedApps) before Show HN before RSS
    assert "https://lovfresh.example/" in urls
    assert "https://prilo.example/" in urls
    assert "https://capybara.example" in urls
    assert "https://shootsaas.example" in urls
    assert "https://extrasaas.example" in urls
    assert urls.index("https://capybara.example") < urls.index("https://shootsaas.example")
    assert urls.index("https://shootsaas.example") < urls.index("https://extrasaas.example")
    # Excluded / already seen / cached
    assert "https://lovcached.example" not in urls
    assert "https://github.com/jimlawruk/aldi-prices" not in urls
    assert "https://github.com/acme/cli" not in urls
    assert "https://dead-app.example" not in urls
    assert "https://low.example" not in urls
    assert new_resolved["https://madewithlovable.com/projects/lov-fresh"] == "https://lovfresh.example/"
    assert new_resolved["https://madewithbolt.com/projects/prilo"] == "https://prilo.example/"


def test_fetch_product_page_context_handles_rich_spa_dead_and_transient():
    import httpx

    from mlnews.digest_sources import fetch_product_page_context

    rich_html = """<html><head>
      <title>Prilo AI - Client Portals</title>
      <meta name="description" content="Client onboarding portals built with AI workflows.">
    </head><body>
      <nav>Home Pricing Login</nav>
      <main>
        <h1>Automated Client Portals</h1>
        <p>Create branded onboarding checklists, collect client files, track milestones,
        and send automated reminders without spreadsheets or endless email threads.</p>
      </main>
      <script>console.log('ignored script noise');</script>
      <footer>Copyright 2026</footer>
    </body></html>"""

    spa_html = '<html><head><title>Vite App</title></head><body><div id="root"></div></body></html>'

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://rich.example/":
            return httpx.Response(200, text=rich_html, headers={"Content-Type": "text/html; charset=utf-8"})
        if u == "https://spa.example/":
            return httpx.Response(200, text=spa_html, headers={"Content-Type": "text/html"})
        if u == "https://pdf.example/":
            return httpx.Response(200, content=b"%PDF-1.4", headers={"Content-Type": "application/pdf"})
        if u == "https://dead.example/":
            return httpx.Response(404)
        if u == "https://blocked.example/":
            return httpx.Response(403)
        if u == "https://down.example/":
            return httpx.Response(503)
        if u == "https://slow.example/":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rich_ctx = fetch_product_page_context(
            client, DigestItem(title="Prilo", url="https://rich.example/", source="Made with Bolt")
        )
        spa_with_summary = fetch_product_page_context(
            client,
            DigestItem(
                title="SpaApp",
                url="https://spa.example/",
                source="Made with Lovable",
                summary="Automated AI invoicing tool for freelance designers.",
            ),
        )
        spa_empty = fetch_product_page_context(
            client,
            DigestItem(title="Empty", url="https://spa.example/", source="Show HN", summary="Too short"),
        )
        pdf_ctx = fetch_product_page_context(
            client,
            DigestItem(
                title="Doc",
                url="https://pdf.example/",
                source="Show HN",
                summary="Long description that should still be treated as non-HTML dead item.",
            ),
        )
        dead_ctx = fetch_product_page_context(
            client,
            DigestItem(
                title="Dead",
                url="https://dead.example/",
                source="Show HN",
                summary="Long summary even though 404 is permanent dead.",
            ),
        )
        blocked_ok = fetch_product_page_context(
            client,
            DigestItem(
                title="Blocked",
                url="https://blocked.example/",
                source="Show HN",
                summary="Detailed showcase summary exceeding forty characters cleanly.",
            ),
        )
        blocked_empty = fetch_product_page_context(
            client, DigestItem(title="Blocked", url="https://blocked.example/", source="Show HN", summary="")
        )
        down_transient = fetch_product_page_context(
            client, DigestItem(title="Down", url="https://down.example/", source="Show HN", summary="")
        )
        timeout_transient = fetch_product_page_context(
            client, DigestItem(title="Slow", url="https://slow.example/", source="Show HN", summary="")
        )
        down_with_summary = fetch_product_page_context(
            client,
            DigestItem(
                title="DownFallback",
                url="https://down.example/",
                source="Made with Bolt",
                summary="Automated AI proposal builder with Stripe billing included.",
            ),
        )

    assert rich_ctx.status == "ok"
    assert rich_ctx.page_title == "Prilo AI - Client Portals"
    assert "Client onboarding portals" in rich_ctx.page_description
    assert "Automated Client Portals" in rich_ctx.page_excerpt
    assert "ignored script noise" not in rich_ctx.page_excerpt
    assert "Pricing Login" not in rich_ctx.page_excerpt

    assert spa_with_summary.status == "fallback_only"
    assert spa_empty.status == "dead"
    assert pdf_ctx.status == "dead"
    assert dead_ctx.status == "dead"
    assert blocked_ok.status == "fallback_only"
    assert blocked_empty.status == "dead"
    assert down_transient.status == "transient_error"
    assert timeout_transient.status == "transient_error"
    assert down_with_summary.status == "fallback_only"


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
