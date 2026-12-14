# Hourly Vibe-Coded Product Spotlight Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the daily AI ideas digest with an hourly single-product Vibe-Coded spotlight pipeline (`python -m mlnews digest`) that curates live, non-open-source products, enriches the chosen product from its live landing page, and publishes a deep-dive Vietnamese analysis to Telegram.

**Architecture:** Reuse the existing `digest` entry point, `digest_state.json` path, and `.github/workflows/digest.yml` path so existing GitHub/cron-job.org triggers keep working without rebinding URLs. Replace GitHub/blog sources with live Vibe Coding showcases (`vibecodedapps.dev/apps.json`, `madewithlovable.com`, `madewithbolt.com`, `vibblelaunch.com`, and live-URL `Show HN`), cache resolved showcase detail links separately from `seen_urls` so unchosen products aren't wasted, fetch landing-page context with SPA/anti-bot fallbacks, and enforce a 45-minute anti-duplicate guard.

**Tech Stack:** Python 3.12, `httpx`, `beautifulsoup4`, `pydantic` v2, `pytest`, `ruff`, GitHub Actions.

**Spec:** [2026-12-14-vibe-product-spotlight-design.md](file:///C:/Users/a/Desktop/Project/MLNews/docs/superpowers/specs/2026-12-14-vibe-product-spotlight-design.md)

## Global Constraints
- Preserve existing 15-minute Telegram relay (`run.yml`, `pipeline.py`, `scraper.py`, `state/state.json`) untouched.
- No headless browsers (Playwright/Selenium); use lightweight `httpx` + `BeautifulSoup` only (HTTP timeouts ~10–20s, workflow timeout 10 minutes).
- Target only real live products (`SaaS`, web apps, mobile apps, end-user AI tools); exclude open-source repos/code hosts (`github.com`, `gitlab.com`, `bitbucket.org`, `npmjs.com`, `pypi.org`).
- Output strict Vietnamese with full diacritics, zero disallowed non-Latin characters, <= 3,200 chars (`title_vi` + `body_vi`), preserving exact product URLs.
- All unit tests run completely offline via `httpx.MockTransport` and pass `..\.tools\python\python.exe -m pytest -v` and `..\.tools\python\python.exe -m ruff check .`.

## Review Focus
1. **SPA (`200 OK`) shell landing pages:** A Vibe-Coded React/Vite app returns `200 OK` with `<div id="root"></div>` (< 80 extracted body chars); when `candidate.summary >= 40` chars, it must fall back to `"fallback_only"` instead of rejecting and blacklisting the app (pinned in Task 3).
2. **Showcase detail cache vs `seen_urls`:** Fetching `/projects/<slug>` or `/app/<slug>` batches of 6–8 projects must cache `detail_url -> external_url` (or `""` for dead/GitHub-only detail pages) in `resolved_detail_urls` without adding unchosen external URLs to `seen_urls` (pinned in Task 1 & Task 2).
3. **Non-HTML and dead landing pages:** Returning `404`/`410` or `Content-Type: application/pdf` must mark that candidate `seen` and advance to the next candidate so the hourly queue never wedges (pinned in Task 3 & Task 4).
4. **Transient error checkpointing:** If candidate #1 is rejected (`404` or `keep=False`) and candidate #2 hits `5xx`/`TransientLLMError`/Telegram `TransientPublishError`, candidate #1 and `resolved_detail_urls` persist, while candidate #2 is NOT marked `seen` and `last_digest_at` is NOT updated (pinned in Task 4).
5. **Backward compatibility & Round-Robin:** Loading an old `state/digest_state.json` containing `last_digest_date` without `last_digest_at` must succeed, and `apps.json` (82 items) must be round-robin interleaved with Lovable/Bolt/VibbleLaunch so fresh launches aren't starved (pinned in Task 1 & Task 2).

---

### Task 1: Models, Hourly State Store, & Default Config

**Files:**
- Modify: `src/mlnews/models.py:56-72`
- Modify: `src/mlnews/state.py:12,68-99`
- Modify: `src/mlnews/config.py:34-41`
- Modify: `.env.example:17`
- Test: `tests/test_digest.py:8-34`

**Interfaces:**
- Produces:
  - `DigestItem(title: str, url: str, source: str, published_at: str = "", summary: str = "", score: int = 0, tool_hint: str = "")` in `src/mlnews/models.py`
  - `ProductPageContext(status: Literal["ok", "fallback_only", "dead", "transient_error"], page_title: str = "", page_description: str = "", page_excerpt: str = "")` in `src/mlnews/models.py`
  - `DigestState(last_digest_at: str = "", last_digest_date: str = "", updated_at: str = "", seen_urls: list[str] = [], resolved_detail_urls: dict[str, str] = {})` in `src/mlnews/models.py`
  - `MAX_DIGEST_SEEN_URLS = 1000`, `MAX_DETAIL_CACHE = 500` in `src/mlnews/state.py`
  - `DigestStateStore.is_too_soon(self, state: DigestState, *, now: datetime | None = None, min_interval_minutes: int = 45) -> bool`
  - `DigestStateStore.record_run(self, state: DigestState, *, published_url: str | None = None, rejected_urls: list[str] | None = None, resolved_details: dict[str, str] | None = None, published_at: str | None = None) -> None`
  - `DEFAULT_DIGEST_RSS_FEEDS: list[str] = []` in `src/mlnews/config.py`

- [ ] **Step 1: Write failing tests for models, hourly state store, backward compatibility, and empty default RSS**

Replace `test_digest_settings_and_state_store_roundtrip_caps_seen_urls` in `tests/test_digest.py` with tests verifying:
```python
def test_digest_settings_and_state_store_roundtrip_caps_and_interval(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DIGEST_RSS_FEEDS", "https://a.example/feed, https://b.example/rss")
    monkeypatch.setenv("DIGEST_STATE_PATH", str(tmp_path / "digest_state.json"))
    settings = Settings.from_env()
    assert DEFAULT_DIGEST_RSS_FEEDS == []
    assert settings.digest_rss_feeds == ["https://a.example/feed", "https://b.example/rss"]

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
    assert len(st.resolved_detail_urls) == 500

    # Published run updates last_digest_at and enforces 45-minute guard
    now = datetime(2026, 12, 14, 7, 30, tzinfo=UTC)
    store.record_run(st, published_url="https://chosen.example", published_at="2026-12-14T07:00:00+00:00")
    store.save(st)
    loaded = store.load()
    assert loaded.last_digest_at == "2026-12-14T07:00:00+00:00"
    assert "https://chosen.example" in loaded.seen_urls
    assert store.is_too_soon(loaded, now=now, min_interval_minutes=45) is True
    assert store.is_too_soon(loaded, now=now + timedelta(minutes=20), min_interval_minutes=45) is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py::test_digest_settings_and_state_store_roundtrip_caps_and_interval -v`
Expected: FAIL (`ImportError` / `AttributeError` on `is_too_soon` / `DEFAULT_DIGEST_RSS_FEEDS != []`).

- [ ] **Step 3: Implement model, state, and config updates**

1. In `src/mlnews/models.py`: add `tool_hint: str = ""` to `DigestItem`, add `ProductPageContext(BaseModel)`, update `DigestState` with `last_digest_at` and `resolved_detail_urls` (keeping `last_digest_date`).
2. In `src/mlnews/state.py`: set `MAX_DIGEST_SEEN_URLS = 1000`, `MAX_DETAIL_CACHE = 500`; add `DigestStateStore.is_too_soon` (parsing `state.last_digest_at` defensively, returning `False` if empty/invalid); update `DigestStateStore.record_run` to append `rejected_urls` + `published_url` (deduplicated, preserving order, capped at 1000), merge `resolved_details` (preserving insertion order, slicing to newest 500 keys when exceeded), and update `last_digest_at` only when `published_url` is given.
3. In `src/mlnews/config.py` and `.env.example`: set `DEFAULT_DIGEST_RSS_FEEDS: list[str] = []` and remove the old blog RSS list from `.env.example`.

- [ ] **Step 4: Run test to verify it passes**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py::test_digest_settings_and_state_store_roundtrip_caps_and_interval -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mlnews/models.py src/mlnews/state.py src/mlnews/config.py .env.example tests/test_digest.py
git commit -m "feat(digest): add hourly state guard, detail cache, and product models"
```

---

### Task 2: Live Vibe-Coded Product Sources & Round-Robin Selector

**Files:**
- Modify: `src/mlnews/digest_sources.py` (full source overhaul; keep `parse_feed_xml`, `fetch_rss_items`, `_clean_html_summary`)
- Test: `tests/test_digest.py`

**Interfaces:**
- Consumes: `DigestItem` from Task 1.
- Produces:
  - `is_product_url(url: str) -> bool`
  - `fetch_vibecodedapps_items(client: httpx.Client, *, timeout: float = 20.0) -> list[DigestItem]`
  - `fetch_showcase_projects(client: httpx.Client, *, list_url: str, detail_prefix: str, source_name: str, tool_hint: str, resolved_cache: dict[str, str], max_detail_fetches: int = 6, timeout: float = 20.0) -> tuple[list[DigestItem], dict[str, str]]`
  - `fetch_hn_items(client: httpx.Client, *, hours: int = 72, min_points: int = 10, timeout: float = 20.0) -> list[DigestItem]`
  - `collect_digest_candidates(client: httpx.Client, *, rss_feeds: list[str], seen_urls: set[str] | None = None, resolved_cache: dict[str, str] | None = None, limit: int = 20, timeout: float = 20.0) -> tuple[list[DigestItem], dict[str, str]]`

- [ ] **Step 1: Write failing tests for all product sources, filtering, detail cache, and round-robin order**

Replace `test_digest_sources_parses_hn_github_rss_atom_and_survives_partial_failure` in `tests/test_digest.py` with tests covering:
- `is_product_url`: rejects `github.com/...`, `gitlab.com/...`, `npmjs.com/...`, `pypi.org/...`, `news.ycombinator.com/...`; accepts `https://prilo.ai/`, `https://capybara.dev`.
- `collect_digest_candidates`:
  - `vibecodedapps.dev/apps.json`: keeps `link_status == "live"` live web app (`https://capybara.example`), skips `link_status != "live"` and skips `https://github.com/user/repo`.
  - `madewithlovable.com/projects` + `madewithbolt.com` + `vibblelaunch.com/browse`: parses `/projects/<slug>` or `/app/<slug>`, uses `resolved_cache` to **skip** re-fetching already-cached detail pages (including negative-cached `""` entries!), fetches only unseen detail pages, extracts `Visit website` / external product URL + `<meta name="description">`, sets `tool_hint` (`"Lovable"`, `"Bolt"`, `"VibbleLaunch"`), and returns newly cached mappings in `new_resolved`.
  - `hn.algolia.com`: fetches `tags=show_hn`, drops `github.com` / self-HN / `score < 10` hits, keeps live product `https://shootsaas.example`.
  - Tier 1 round-robin interleaving: `Lovable[0], Bolt[0], VibbleLaunch[0], VibeCodedApps[0], Lovable[1], ...` come before `Show HN`, which comes before optional `rss_feeds`.
  - `seen_urls` removes already-published product URLs without dropping unchosen items from `resolved_cache`.
  - One failing directory (`500`) does not break the remaining sources.

- [ ] **Step 2: Run test to verify it fails**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py -k "digest_sources" -v`
Expected: FAIL.

- [ ] **Step 3: Implement Vibe-Coded product sources and round-robin collector in `src/mlnews/digest_sources.py`**

Key design details not implied solely by the signatures:
- Exclude `_CODE_OR_BLOG_HOSTS = {"github.com", "gitlab.com", "bitbucket.org", "npmjs.com", "pypi.org", "arxiv.org", "news.ycombinator.com", "medium.com", "substack.com"}` and showcase/social/platform domains (`madewithlovable.com`, `madewithbolt.com`, `vibblelaunch.com`, `lovable.dev`, `bolt.new`, `v0.dev`, `replit.com`, `x.com`, `twitter.com`, `facebook.com`, `linkedin.com`, `instagram.com`, `youtube.com`, `discord.gg`, `discord.com`, `reddit.com`, `plausible.io`, `fonts.googleapis.com`) when extracting external product URLs from showcase detail pages.
- In `fetch_showcase_projects`: match `<a href>` containing `detail_prefix` (supporting both relative `/projects/...` and absolute URLs), normalize with `urljoin(list_url, href)`, dedupe preserving listing order. If `detail_url in resolved_cache`: reuse cached `ext_url` (skip if `""`). Otherwise up to `max_detail_fetches` fresh pages: fetch detail HTML, prioritize `<a>` whose text mentions `"visit"` / `"website"` / `"live"` / `"try"` / `"launch"` or whose text starts with `http`, falling back to first non-excluded `is_product_url` link; store `new_resolved[detail_url] = ext_url or ""`.
- Strip `fetch_github_repos` completely.
- Round-robin zip across the 4 Tier 1 lists using `itertools.zip_longest`, then append `Show HN` sorted by `(score, published_at)` desc, then `rss_feeds`, deduplicating normalized URLs against `seen_urls`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py -k "digest_sources" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mlnews/digest_sources.py tests/test_digest.py
git commit -m "feat(digest): source live vibe-coded products with detail caching"
```

---

### Task 3: Landing Page Deep Context Fetcher

**Files:**
- Modify: `src/mlnews/digest_sources.py` (add `fetch_product_page_context`)
- Test: `tests/test_digest.py`

**Interfaces:**
- Consumes: `DigestItem`, `ProductPageContext` from Task 1.
- Produces:
  - `fetch_product_page_context(client: httpx.Client, item: DigestItem, *, timeout: float = 12.0, max_bytes: int = 512_000) -> ProductPageContext`

- [ ] **Step 1: Write failing tests for landing-page extraction and SPA/HTTP fallback rules**

Add `test_fetch_product_page_context_handles_rich_spa_dead_and_transient` in `tests/test_digest.py` asserting:
1. `200 OK` HTML with `<title>`, `<meta name="description">`, `<main>` text (>= 80 chars), ignoring `<script>`/`<nav>`/`<footer>` → `status == "ok"`, populated `page_title`, `page_description`, `page_excerpt`.
2. `200 OK` empty SPA shell (`<div id="root"></div>`, < 80 extracted chars) + `item.summary` of >= 40 chars → `status == "fallback_only"`.
3. `200 OK` empty SPA shell + short `item.summary` (< 40 chars) → `status == "dead"`.
4. `404` or `200` with `Content-Type: application/pdf` → `status == "dead"`.
5. `403` with `item.summary >= 40` chars → `status == "fallback_only"`; `403` with empty summary → `status == "dead"`.
6. `503` or `httpx.TimeoutException` with empty summary → `status == "transient_error"`; with `item.summary >= 40` chars → `status == "fallback_only"`.

- [ ] **Step 2: Run test to verify it fails**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py::test_fetch_product_page_context_handles_rich_spa_dead_and_transient -v`
Expected: FAIL (`ImportError` on `fetch_product_page_context`).

- [ ] **Step 3: Implement `fetch_product_page_context` in `src/mlnews/digest_sources.py`**

Read at most `max_bytes` using `client.stream("GET", item.url, ...)`, inspect status code & `Content-Type` (`text/html` or `xhtml`), extract `<title>`, `meta[name="description"]` / `meta[property="og:description"]`, decompose noise tags (`script`, `style`, `noscript`, `svg`, `nav`, `footer`, `header`), extract text from `<main>`/`<article>`/`<body>` capped at 3,500 chars, and apply the exact status rules above.

- [ ] **Step 4: Run test to verify it passes**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py::test_fetch_product_page_context_handles_rich_spa_dead_and_transient -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mlnews/digest_sources.py tests/test_digest.py
git commit -m "feat(digest): add live landing page extractor with SPA fallback"
```

---

### Task 4: Deep-Dive LLM Prompt, Telegram HTML Formatter, Hourly Orchestrator & CLI

**Files:**
- Modify: `src/mlnews/llm.py:74-95,462-469`
- Modify: `src/mlnews/publisher.py:280-302`
- Modify: `src/mlnews/digest.py:1-89`
- Modify: `src/mlnews/__main__.py:40-94`
- Test: `tests/test_digest.py`

**Interfaces:**
- Consumes: `DigestItem`, `ProductPageContext`, `DigestStateStore`, `collect_digest_candidates`, `fetch_product_page_context` from Tasks 1–3; `TelegramPublisher`, `TransientPublishError`, `PermanentPublishError` from `publisher.py`; `LLMHub`, `TransientLLMError`, `ContentLLMError` from `llm.py`.
- Produces:
  - `LLMHub.summarize_digest(self, item: DigestItem, page: ProductPageContext | None = None) -> tuple[LLMResult, str]`
  - `format_digest_html(result: LLMResult, *, include_source_link: bool = True, target_channel_id: str = "", channel_tag: str = "") -> str` (with `default_emoji="🚀"`)
  - `run_digest(settings: Settings, *, fetch_fn: Callable[[set[str], dict[str, str]], tuple[list[DigestItem], dict[str, str]]], page_fetch_fn: Callable[[DigestItem], ProductPageContext], llm, publisher, store: DigestStateStore, dry_run: bool = False, force: bool = False, now: datetime | None = None) -> dict`

- [ ] **Step 1: Write failing tests for deep-dive prompt/HTML formatting and hourly orchestrator state transitions**

Update `test_llm_summarize_digest_and_format_digest_html`, `test_run_digest_respects_same_day_guard_force_and_dry_run` (renamed to `test_run_digest_hourly_guard_candidate_loop_and_error_checkpointing`), and add CLI wiring assertions in `tests/test_digest.py`:
- LLM payload includes `page_title`, `page_description`, `page_excerpt` when `ProductPageContext` is passed; `_DIGEST_PROMPT` instructs rejecting open-source repos/blogs and writing structured Vietnamese deep-dive (`Bài toán`, `Tính năng`, `Vibe Coding`, `Gợi ý cho builder Việt Nam`, `[Trải nghiệm tại đây](url)`).
- `format_digest_html` prepends `🚀` (`<b>🚀 ...</b>`) and formats footer `#VibeCoding`.
- Orchestrator tests verify:
  1. `--dry-run` previews 1 product without publishing or mutating `digest_state.json`.
  2. Candidate #1 `dead` + Candidate #2 `keep=False` + Candidate #3 `keep=True` publishes Candidate #3, saves `last_digest_at`, saves `#1, #2, #3` in `seen_urls` + `resolved_detail_urls`, and leaves Candidate #4 **unmarked**.
  3. Immediate re-run (< 45 min, `force=False`) returns `skipped_reason == "TOO_SOON"` with 0 HTTP fetches and 0 LLM calls; `force=True` runs again.
  4. When Candidate #1 is `dead` and Candidate #2 triggers `TransientLLMError` (or `TransientPublishError`): `halted=True`, `last_digest_at` is NOT updated, `#1` IS recorded in `seen_urls` (+ `resolved_detail_urls`), and `#2` is NOT in `seen_urls`.
  5. When all 3 tried candidates return `dead` or `keep=False`: returns `skipped_reason == "FILTERED_OUT"`, marks those 3 in `seen_urls`, leaves `last_digest_at` unchanged.
  6. `main(["digest", "--dry-run"])` wires `collect_digest_candidates` and `fetch_product_page_context` cleanly (mocked).

- [ ] **Step 2: Run tests to verify they fail**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement prompt, formatter, `run_digest`, and CLI wiring**

1. Update `_DIGEST_PROMPT` and `LLMHub.summarize_digest(self, item: DigestItem, page: ProductPageContext | None = None)` in `src/mlnews/llm.py`.
2. Update `format_digest_html` in `src/mlnews/publisher.py` to use `default_emoji="🚀"`.
3. Rewrite `src/mlnews/digest.py` with `MAX_CANDIDATES_PER_RUN = 3`, `MIN_DIGEST_INTERVAL_MINUTES = 45`, catching `(TransientLLMError, ContentLLMError)` and `(TransientPublishError, PermanentPublishError)` cleanly with the exact checkpointing contract above. Return summary keys: `dry_run`, `checked_at`, `candidates`, `tried`, `published`, `selected_url`, `skipped_reason`, `model`, `halted`, `halt_reason` (plus `preview_title`, `preview_html_len` on dry-run).
4. Update `src/mlnews/__main__.py` `digest` branch to pass `fetch_fn` (forwarding `seen` and `resolved_cache`) and `page_fetch_fn=lambda item: fetch_product_page_context(client, item, timeout=min(15.0, settings.request_timeout))`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `..\.tools\python\python.exe -m pytest tests/test_digest.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mlnews/llm.py src/mlnews/publisher.py src/mlnews/digest.py src/mlnews/__main__.py tests/test_digest.py
git commit -m "feat(digest): spotlight one live vibe-coded product hourly"
```

---

### Task 5: Hourly Workflow, Clean State, Documentation & Full Verification

**Files:**
- Modify: `.github/workflows/digest.yml`
- Modify: `state/digest_state.json`
- Modify: `README.md:35,44-47`

**Interfaces:**
- Consumes: CLI `python -m mlnews digest [--dry-run] [--force]` from Task 4.
- Produces: Hourly GitHub Actions workflow `.github/workflows/digest.yml` (`cron: '0 * * * *'`), clean initial `state/digest_state.json`, updated `README.md`.

- [ ] **Step 1: Update `.github/workflows/digest.yml`**

- Keep file path `.github/workflows/digest.yml`.
- Rename workflow `name: Hourly Vibe Coding Product Spotlight`.
- Change schedule to `- cron: '0 * * * *'`.
- Update `force` input description to `Force run even if posted within the last 45 minutes` (`default: true`).
- Update step name `Run Hourly Vibe Coding Product Spotlight`.

- [ ] **Step 2: Reset `state/digest_state.json` to clean v2 hourly schema**

```json
{
  "last_digest_at": "",
  "last_digest_date": "",
  "updated_at": "",
  "seen_urls": [],
  "resolved_detail_urls": {}
}
```

- [ ] **Step 3: Update `README.md` digest section & variables table**

Document the hourly Vibe-Coded Product Spotlight (sources: `vibecodedapps.dev`, `madewithlovable.com`, `madewithbolt.com`, `vibblelaunch.com`, `Show HN`; cron `0 * * * *` + `cron-job.org` 1h note; optional `DIGEST_RSS_FEEDS`).

- [ ] **Step 4: Run full test suite and linter**

Run:
- `..\.tools\python\python.exe -m pytest -v`
- `..\.tools\python\python.exe -m ruff check .`
Expected: All tests pass (`0` failures, `0` skipped) and `ruff check .` exits with code `0`.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/digest.yml state/digest_state.json README.md
git commit -m "chore(digest): switch workflow to hourly vibe product spotlight"
```
