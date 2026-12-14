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
        items, new_resolved, _ = collect_digest_candidates(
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
            vib_items, vib_resolved, _ = fetch_showcase_projects(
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
    import json

    import httpx

    from mlnews.llm import LLMHub
    from mlnews.publisher import TelegramPublisher, format_digest_html

    captured_payloads: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(request.content.decode("utf-8"))
        payload = (
            '{"keep": true, "reason": "ok", "category": "#VibeCoding", '
            '"title_vi": "Prilo AI — Cổng onboarding khách hàng tự động", '
            '"body_vi": "**Bài toán & Đối tượng:** Giúp agency onboarding khách hàng gọn.\\n\\n'
            '**Tính năng & Cách hoạt động:** Checklist tự động và thu thập file.\\n\\n'
            '[Trải nghiệm tại đây](https://prilo.example/)"}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(
        gemini_api_key="g-key",
        gemini_models=["gemini-3.8-flash"],
        target_channel_id="@AIVN_NEWS",
    )
    item = DigestItem(
        title="Prilo",
        url="https://prilo.example/",
        source="Made with Bolt",
        summary="Client onboarding portal built with Bolt.",
        score=60,
        tool_hint="Bolt",
    )
    page = ProductPageContext(
        status="ok",
        page_title="Prilo AI - Client Portals",
        page_description="Client onboarding portals.",
        page_excerpt="Create branded onboarding checklists and collect client files automatically.",
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, model = LLMHub(settings, client).summarize_digest(item, page)

    assert model == "gemini:gemini-3.8-flash"
    req_json = json.loads(captured_payloads[0])
    user_msg = req_json["messages"][-1]["content"]
    assert "Client onboarding portals." in user_msg
    assert "Create branded onboarding checklists" in user_msg
    assert "Bolt" in user_msg

    html_out = format_digest_html(res, target_channel_id="@AIVN_NEWS", channel_tag="")
    assert "<b>🚀 Prilo AI — Cổng onboarding khách hàng tự động</b>" in html_out
    assert "<b>Bài toán &amp; Đối tượng:</b>" in html_out
    assert '<a href="https://prilo.example/">Trải nghiệm tại đây</a>' in html_out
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


def test_run_digest_hourly_guard_candidate_loop_and_error_checkpointing(tmp_path: Path):
    from mlnews.digest import run_digest
    from mlnews.llm import TransientLLMError
    from mlnews.models import LLMResult
    from mlnews.publisher import TransientPublishError

    store = DigestStateStore(tmp_path / "digest_state.json")
    c1 = DigestItem(
        title="DeadApp", url="https://dead.example", source="Made with Lovable", tool_hint="Lovable"
    )
    c2 = DigestItem(title="OssRepo", url="https://oss.example", source="Show HN")
    c3 = DigestItem(title="RealApp", url="https://real.example", source="Made with Bolt", tool_hint="Bolt")
    c4 = DigestItem(title="NextHour", url="https://next.example", source="VibeCodedApps")

    class FakeDigestLLM:
        def __init__(self):
            self.calls: list[str] = []
            self.fail_on: str | None = None

        def summarize_digest(self, candidate: DigestItem, page: ProductPageContext | None = None):
            self.calls.append(candidate.url)
            if self.fail_on and candidate.url == self.fail_on:
                raise TransientLLMError("rate limit")
            if candidate.url == "https://oss.example":
                return LLMResult(keep=False, reason="open source script"), "gemini:gemini-3.8-flash"
            return (
                LLMResult(
                    keep=True,
                    reason="ok",
                    category="#VibeCoding",
                    title_vi=f"{candidate.title} — Công cụ AI chạy thật",
                    body_vi=f"**Chi tiết:** Phân tích sâu. [Trải nghiệm tại đây]({candidate.url})",
                ),
                "gemini:gemini-3.8-flash",
            )

    class FakePub:
        def __init__(self):
            self.messages: list[str] = []
            self.fail_next = False

        def publish_html(self, html_text: str):
            if self.fail_next:
                self.fail_next = False
                raise TransientPublishError("tg 429")
            self.messages.append(html_text)

    def page_fetch(item: DigestItem) -> ProductPageContext:
        if item.url == "https://dead.example":
            return ProductPageContext(status="dead")
        return ProductPageContext(
            status="ok", page_title=item.title, page_excerpt="Full landing copy here." * 5
        )

    llm = FakeDigestLLM()
    pub = FakePub()
    base_time = datetime(2026, 12, 14, 8, 0, tzinfo=UTC)
    details_batch = {"https://madewithbolt.com/projects/real": "https://real.example"}

    # Dry-run previews 1st valid item without publishing or mutating state
    dry_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: ([c1, c2, c3, c4], details_batch, {}),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=True,
        now=base_time,
    )
    assert dry_summary["published"] is True
    assert dry_summary["selected_url"] == "https://real.example"
    assert pub.messages == []
    assert store.load().last_digest_at == ""
    assert store.load().seen_urls == []

    # Real run skips c1 (dead) and c2 (keep=False), publishes c3, and leaves c4 unmarked!
    live_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: ([c1, c2, c3, c4], details_batch, {}),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=False,
        now=base_time,
    )
    assert live_summary["published"] is True
    assert live_summary["selected_url"] == "https://real.example"
    assert len(pub.messages) == 1
    st = store.load()
    assert st.last_digest_at != ""
    assert st.seen_urls == ["https://dead.example", "https://oss.example", "https://real.example"]
    assert "https://next.example" not in st.seen_urls
    assert st.resolved_detail_urls == details_batch

    # Re-run within 45 min without force skips immediately with 0 LLM calls
    calls_before = len(llm.calls)
    too_soon = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: ([c4], {}, {}),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store,
        dry_run=False,
        force=False,
        now=base_time + timedelta(minutes=20),
    )
    assert too_soon["skipped_reason"] == "TOO_SOON"
    assert len(llm.calls) == calls_before

    # Mid-run halt on LLM/publish error saves prior rejected c1_new & detail cache, NOT failing c5!
    store2 = DigestStateStore(tmp_path / "digest_state2.json")
    c5 = DigestItem(title="FailItem", url="https://fail-llm.example", source="Made with Lovable")
    llm.fail_on = "https://fail-llm.example"
    halt_summary = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: (
            [c1, c5],
            {"https://dir.example/1": "https://fail-llm.example"},
            {},
        ),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store2,
        dry_run=False,
        now=base_time,
    )
    assert halt_summary["halted"] is True
    st2 = store2.load()
    assert st2.last_digest_at == ""
    assert st2.seen_urls == ["https://dead.example"]
    assert "https://fail-llm.example" not in st2.seen_urls
    assert st2.resolved_detail_urls == {"https://dir.example/1": "https://fail-llm.example"}

    # Publish error also halts without marking the chosen URL as seen or updating last_digest_at
    llm.fail_on = None
    pub.fail_next = True
    pub_halt = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: ([c5], {}, {}),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store2,
        dry_run=False,
        force=True,
        now=base_time + timedelta(hours=1),
    )
    assert pub_halt["halted"] is True
    assert "https://fail-llm.example" not in store2.load().seen_urls
    assert store2.load().last_digest_at == ""

    # All 3 candidates rejected -> FILTERED_OUT, seen updated, last_digest_at untouched
    store3 = DigestStateStore(tmp_path / "digest_state3.json")
    filtered = run_digest(
        Settings(),
        fetch_fn=lambda seen, cache, meta: ([c1, c2], {}, {}),
        page_fetch_fn=page_fetch,
        llm=llm,
        publisher=pub,
        store=store3,
        dry_run=False,
        now=base_time,
    )
    assert filtered["skipped_reason"] == "FILTERED_OUT"
    assert store3.load().seen_urls == ["https://dead.example", "https://oss.example"]
    assert store3.load().last_digest_at == ""


def test_cli_digest_requires_llm_key_and_supports_dry_run_flag(monkeypatch, tmp_path: Path):
    import httpx

    from mlnews.__main__ import main

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert main(["digest", "--dry-run"]) == 2

    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    monkeypatch.setenv("DIGEST_STATE_PATH", str(tmp_path / "digest_state.json"))

    def mock_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "vibecodedapps.dev/apps.json" in u:
            return httpx.Response(
                200,
                json={
                    "apps": [
                        {
                            "name": "CapyApp",
                            "url": "https://capy.example/",
                            "description": "A cozy AI scheduler for creative indie teams.",
                            "link_status": "live",
                        }
                    ]
                },
            )
        if "capy.example" in u:
            return httpx.Response(
                200,
                text="<html><head><title>CapyApp</title></head><body><main>"
                + ("CapyApp schedules creative workflows automatically. " * 4)
                + "</main></body></html>",
                headers={"Content-Type": "text/html"},
            )
        if "generativelanguage.googleapis.com" in u:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#VibeCoding", '
                '"title_vi": "CapyApp — Lịch làm việc thông minh", '
                '"body_vi": "**Tính năng:** Lên lịch tự động. [Trải nghiệm tại đây](https://capy.example/)"}'
            )
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": payload}}]},
            )
        return httpx.Response(200, json={"hits": []})

    orig_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(mock_handler)),
    )
    assert main(["digest", "--dry-run"]) == 0


def test_cached_showcase_item_preserves_metadata_for_spa_fallback(tmp_path: Path):
    import httpx

    from mlnews.digest_sources import collect_digest_candidates, fetch_product_page_context

    list_html = '<html><body><a href="/projects/prilo">Prilo</a></body></html>'
    detail_html = """<html><head>
      <title>Prilo AI | Made with Lovable</title>
      <meta name="description" content="Automated client onboarding portal with AI checklists and tracking.">
    </head><body>
      <a href="https://prilo.example/">Visit website</a>
    </body></html>"""
    spa_html = '<html><head><title>Prilo</title></head><body><div id="root"></div></body></html>'

    allow_detail_fetch = True

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://madewithlovable.com/projects":
            return httpx.Response(200, text=list_html)
        if u == "https://madewithlovable.com/projects/prilo":
            if not allow_detail_fetch:
                raise AssertionError("Detail page should be served from cache on Run #2")
            return httpx.Response(200, text=detail_html)
        if u == "https://prilo.example/":
            return httpx.Response(200, text=spa_html, headers={"Content-Type": "text/html"})
        return httpx.Response(404)

    store = DigestStateStore(tmp_path / "digest_state.json")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items1, res1, meta1 = collect_digest_candidates(
            client, rss_feeds=[], seen_urls=set(), resolved_cache={}, resolved_meta_cache={}
        )
        assert len(items1) == 1
        assert "Automated client onboarding portal" in items1[0].summary

        st = store.load()
        store.record_run(st, resolved_details=res1, resolved_meta=meta1)
        store.save(st)

        # Run #2 uses persisted state cache without refetching detail page
        allow_detail_fetch = False
        reloaded = store.load()
        items2, _, _ = collect_digest_candidates(
            client,
            rss_feeds=[],
            seen_urls=set(reloaded.seen_urls),
            resolved_cache=dict(reloaded.resolved_detail_urls),
            resolved_meta_cache=dict(reloaded.resolved_detail_meta),
        )
        assert len(items2) == 1
        assert items2[0].title == "Prilo AI"
        assert "Automated client onboarding portal" in items2[0].summary

        ctx = fetch_product_page_context(client, items2[0])
        assert ctx.status == "fallback_only"


def test_tier1_round_robin_pre_filters_seen_urls_before_interleaving():
    import httpx

    from mlnews.digest_sources import collect_digest_candidates

    lov_list = """<html><body>
      <a href="/projects/lov0">Lov0</a>
      <a href="/projects/lov1">Lov1</a>
      <a href="/projects/lov2">Lov2</a>
    </body></html>"""
    bolt_list = """<html><body>
      <a href="/projects/bolt0">Bolt0</a>
      <a href="/projects/bolt1">Bolt1</a>
    </body></html>"""
    apps_json = {
        "apps": [
            {"name": "App0", "url": "https://app0.example/", "description": "Seen", "link_status": "live"},
            {"name": "App1", "url": "https://app1.example/", "description": "First", "link_status": "live"},
            {"name": "App2", "url": "https://app2.example/", "description": "Second", "link_status": "live"},
        ]
    }
    resolved_cache = {
        "https://madewithlovable.com/projects/lov0": "https://lov0.example/",
        "https://madewithlovable.com/projects/lov1": "https://lov1.example/",
        "https://madewithlovable.com/projects/lov2": "https://lov2.example/",
        "https://madewithbolt.com/projects/bolt0": "https://bolt0.example/",
        "https://madewithbolt.com/projects/bolt1": "https://bolt1.example/",
    }
    seen_urls = {"https://lov0.example", "https://lov1.example", "https://app0.example"}

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://madewithlovable.com/projects":
            return httpx.Response(200, text=lov_list)
        if u == "https://madewithbolt.com":
            return httpx.Response(200, text=bolt_list)
        if u == "https://vibecodedapps.dev/apps.json":
            return httpx.Response(200, json=apps_json)
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        items, _, _ = collect_digest_candidates(
            client,
            rss_feeds=[],
            seen_urls=seen_urls,
            resolved_cache=resolved_cache,
            limit=3,
        )

    assert [i.url for i in items] == [
        "https://lov2.example/",
        "https://bolt0.example/",
        "https://app1.example/",
    ]
