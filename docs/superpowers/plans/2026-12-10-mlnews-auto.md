# MLNews Auto Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild `C:\Users\a\Desktop\Project\MLNews` from scratch as a 100% automatic Python 3.12 bot running on GitHub Actions that scrapes `https://t.me/s/ai_machinelearning_big_data`, filters out Russia-local/ad posts and translates global AI/ML posts into Vietnamese via OpenRouter `:free` models with fallback, and publishes text/photos to a Vietnamese Telegram channel via Bot API.

**Architecture:** Clean, modular 6-file Python package (`config`, `models`, `state`, `scraper`, `llm`, `publisher`, `pipeline`) with zero Telethon/MTProto dependency. State (`last_post_id`, `retry_counts`, capped 200-item `recent_posts`) is stored in `state/state.json` in the repo and committed by GitHub Actions on cron (`*/30 * * * *`) or manual `workflow_dispatch`.

**Tech Stack:** Python 3.12+, `httpx`, `beautifulsoup4`, `pydantic`, `python-dotenv`, `pytest`, `ruff`, GitHub Actions. (Local test runner on this machine: `C:\Users\a\Desktop\Project\.tools\python\python.exe`.)

**Spec:** `C:\Users\a\.gemini\antigravity\brain\5cdb9cd2-e445-4621-b1e2-a64c38dbb749\design.md`

## Global Constraints
- Python 3.12+ on GitHub Actions `ubuntu-latest` (and Windows local dev using `..\.tools\python\python.exe`).
- Minimal required secrets/vars: `OPENROUTER_API_KEY`, `TG_BOT_TOKEN`, `TARGET_CHANNEL_ID` (no `TG_API_ID`, `TG_API_HASH`, or `TG_STRING_SESSION`).
- Never commit `.env` or secrets; back up existing `MLNews\.env` to scratch before wiping `C:\Users\a\Desktop\Project\MLNews`.
- Single-pass OpenRouter `:free` JSON filter+translate with fallback across `OPENROUTER_MODELS`; reject translated output containing Cyrillic (`[\u0400-\u04FF]`).
- Poison-pill guard: transient failures stop the run without advancing `last_post_id` (incrementing `retry_counts`); after 3 failed runs or permanent Telegram `4xx` (non-`429`), mark `failed_skipped` and advance `last_post_id`.
- First run with `last_post_id == 0` anchors at the latest source post without publishing history unless `init_count > 0` is explicitly passed.

## Review Focus
- Hidden `<a href>` links inside Russian text (display text ≠ URL) must keep their URLs intact in extracted text so the LLM preserves source links. (Pinned in Task 2)
- OpenRouter `:free` models wrapping JSON in markdown code fences (` ```json ... ``` `) must parse cleanly instead of triggering false failures. (Pinned in Task 3)
- Special HTML characters (`<`, `>`, `&`) in translated technical text (e.g., `O(n) < O(n^2) & R&D`) must be escaped without breaking Telegram HTML tags. (Pinned in Task 4)
- Telegram CDN photo download failures (404/timeout) must gracefully fall back to text-only `sendMessage` rather than stalling the post. (Pinned in Task 4)
- Runs with 0 new posts after `last_post_id` must exit cleanly with 0 LLM calls and without mutating `state/state.json`. (Pinned in Task 5)

---

### Task 1: Clean-slate Reset, Scaffolding, Config & State

**Files:**
- Backup (if present): `C:\Users\a\Desktop\Project\MLNews\.env` → `C:\Users\a\.gemini\antigravity\brain\5cdb9cd2-e445-4621-b1e2-a64c38dbb749\scratch\old_mlnews.env.bak`
- Recreate directory: `C:\Users\a\Desktop\Project\MLNews\` (with `git init -b main`)
- Create: `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`, `state/state.json`
- Create: `src/mlnews/__init__.py`, `src/mlnews/models.py`, `src/mlnews/config.py`, `src/mlnews/state.py`
- Test: `tests/test_config_state.py`

**Interfaces:**
- Produces:
  - `SourcePost(post_id: int, url: str, published_at: str, text: str, photo_urls: list[str], has_unsupported_media: bool = False)` (Pydantic `BaseModel`)
  - `LLMResult(keep: bool, reason: str, category: str = "", title_vi: str = "", body_vi: str = "")` (Pydantic `BaseModel`)
  - `PostRecord(post_id: int, status: Literal["published", "skipped", "failed_skipped"], reason: str = "", model_used: str = "", processed_at: str = "")`
  - `State(last_post_id: int = 0, updated_at: str = "", retry_counts: dict[str, int] = {}, recent_posts: list[PostRecord] = [])`
  - `Settings.from_env() -> Settings` with fields: `openrouter_api_key: str`, `openrouter_models: list[str]`, `tg_bot_token: str`, `target_channel_id: str`, `source_channel: str = "ai_machinelearning_big_data"`, `max_posts_per_run: int = 8`, `include_source_link: bool = True`, `state_path: Path = Path("state/state.json")`, `request_timeout: float = 30.0`, `max_retries_per_post: int = 3`
  - `StateStore(path: Path)` with `load() -> State`, `save(state: State) -> None`, `record_result(state: State, record: PostRecord, advance_cursor: bool = True) -> None`, `record_retry(state: State, post_id: int) -> int`

- [ ] **Step 1: Back up old `.env`, wipe `C:\Users\a\Desktop\Project\MLNews`, initialize fresh git repo, and install `beautifulsoup4` + editable package**
  - Copy `MLNews\.env` to scratch backup if it exists.
  - Remove `C:\Users\a\Desktop\Project\MLNews` and recreate it empty.
  - Run `git init -b main` inside `C:\Users\a\Desktop\Project\MLNews`.
  - Create `pyproject.toml`, `requirements.txt` (`httpx`, `beautifulsoup4`, `pydantic`, `python-dotenv`), `.gitignore` (`.env`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `*.egg-info/`), `.env.example`, initial `state/state.json` (`{"last_post_id": 0, "updated_at": "", "retry_counts": {}, "recent_posts": []}`).
  - Ensure `beautifulsoup4` is installed in `..\.tools\python\python.exe` and install editable package (`pip install --no-deps --no-build-isolation -e .`).

- [ ] **Step 2: Write failing tests in `tests/test_config_state.py`**

```python
from pathlib import Path
from mlnews.config import Settings
from mlnews.models import PostRecord, State
from mlnews.state import StateStore


def test_settings_from_env_parses_models_and_defaults(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setenv("TG_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TARGET_CHANNEL_ID", "@vn_ai_news")
    monkeypatch.setenv("OPENROUTER_MODELS", "model/a:free, model/b:free")
    monkeypatch.setenv("MAX_POSTS_PER_RUN", "5")
    monkeypatch.setenv("INCLUDE_SOURCE_LINK", "false")

    s = Settings.from_env()
    assert s.openrouter_models == ["model/a:free", "model/b:free"]
    assert s.max_posts_per_run == 5
    assert s.include_source_link is False
    assert s.source_channel == "ai_machinelearning_big_data"
    assert s.max_retries_per_post == 3


def test_state_store_roundtrip_caps_recent_posts_and_clears_retry(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    state = store.load()
    assert state.last_post_id == 0

    assert store.record_retry(state, 100) == 1
    assert store.record_retry(state, 100) == 2

    for i in range(1, 215):
        store.record_result(state, PostRecord(post_id=i, status="published", model_used="m1"))
    store.save(state)

    loaded = store.load()
    assert loaded.last_post_id == 214
    assert len(loaded.recent_posts) == 200
    assert loaded.recent_posts[0].post_id == 15
    assert "100" not in loaded.retry_counts
```

- [ ] **Step 3: Run test to verify it fails**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_config_state.py -v`
  - Expected: FAIL (`ModuleNotFoundError` / missing classes).

- [ ] **Step 4: Implement `src/mlnews/__init__.py`, `models.py`, `config.py`, `state.py`**
  - `config.py`: load `.env` via `dotenv.load_dotenv(override=False)`, provide sensible default `:free` OpenRouter models (`["google/gemma-3-27b-it:free", "meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen3-235b-a22b:free", "deepseek/deepseek-r1-0528:free"]`), validate numeric bounds.
  - `state.py`: atomic write (temp file + `os.replace`), prune `recent_posts` to last 200 entries, clear `retry_counts[str(post_id)]` when `record_result` advances cursor.

- [ ] **Step 5: Run tests & commit**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_config_state.py -v`
  - Expected: PASS.
  - Commit: `git add . && git commit -m "feat: scaffold MLNews v2 with config, models, and state store"`

---

### Task 2: Telegram Web Preview Scraper (`scraper.py`)

**Files:**
- Create: `src/mlnews/scraper.py`
- Test: `tests/test_scraper.py`

**Interfaces:**
- Consumes: `SourcePost` from `mlnews.models`
- Produces:
  - `parse_channel_html(html: str, channel: str) -> list[SourcePost]`
  - `fetch_posts_after(client: httpx.Client, channel: str, last_post_id: int, max_pages: int = 3) -> list[SourcePost]`

- [ ] **Step 1: Write failing tests in `tests/test_scraper.py`**

```python
import httpx
from mlnews.scraper import fetch_posts_after, parse_channel_html

SAMPLE_HTML = """
<div class="tgme_widget_message" data-post="ai_machinelearning_big_data/100">
  <div class="tgme_widget_message_service_date">December 10</div>
</div>
<div class="tgme_widget_message" data-post="ai_machinelearning_big_data/101">
  <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.example/1.jpg')"></a>
  <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.example/2.jpg')"></a>
  <div class="tgme_widget_message_text">Новый релиз <a href="https://arxiv.org/abs/2612.0001">paper</a><br/>Детали тут</div>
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
    page1 = '<div class="tgme_widget_message" data-post="ch/15"><div class="tgme_widget_message_text">P15</div><time datetime="2026-12-10T10:00:00+00:00"></time></div>'
    page2 = '<div class="tgme_widget_message" data-post="ch/12"><div class="tgme_widget_message_text">P12</div><time datetime="2026-12-10T09:00:00+00:00"></time></div>'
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
```

- [ ] **Step 2: Run test to verify it fails**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_scraper.py -v`
  - Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/mlnews/scraper.py`**
  - Use `BeautifulSoup(html, "html.parser")` to find `.tgme_widget_message[data-post]`.
  - Skip service messages and posts whose `.tgme_widget_message_text` is missing or whitespace-only.
  - Convert `<br>` to `\n`; for `<a href="http...">label</a>` where `href` is not already in `label`, format inline as `label (href)` so hidden URLs are never lost.
  - Extract photo URLs via regex `background-image:\s*url\(['"]?(https?://[^'")]+)['"]?\)` from `.tgme_widget_message_photo_wrap` (deduplicated, order-preserving).
  - In `fetch_posts_after`: fetch `https://t.me/s/{channel}`, collect posts with `post_id > last_post_id`; if `last_post_id > 0` and the minimum `post_id` seen on the page is still `> last_post_id + 1`, paginate via `?before={min_id}` up to `max_pages`; deduplicate by `post_id` and sort ascending.

- [ ] **Step 4: Run tests & commit**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_scraper.py -v`
  - Expected: PASS.
  - Commit: `git add src/mlnews/scraper.py tests/test_scraper.py && git commit -m "feat: add Telegram web preview scraper with pagination"`

---

### Task 3: OpenRouter Free LLM Filter & Translator (`llm.py`)

**Files:**
- Create: `src/mlnews/llm.py`
- Test: `tests/test_llm.py`

**Interfaces:**
- Consumes: `Settings` from `mlnews.config`, `SourcePost`, `LLMResult` from `mlnews.models`
- Produces:
  - `class TransientLLMError(Exception)` (all fallback models hit 429/5xx/timeout/network)
  - `class ContentLLMError(Exception)` (all fallback models returned invalid JSON or leftover Cyrillic)
  - `is_obvious_ad(post: SourcePost) -> str | None`
  - `has_cyrillic(text: str) -> bool`
  - `class OpenRouterClient(settings: Settings, client: httpx.Client)` with `filter_and_translate(post: SourcePost) -> tuple[LLMResult, str]` (returns `(result, model_used)`)

- [ ] **Step 1: Write failing tests in `tests/test_llm.py`**

```python
import json
import httpx
import pytest
from mlnews.config import Settings
from mlnews.llm import ContentLLMError, OpenRouterClient, TransientLLMError, has_cyrillic, is_obvious_ad
from mlnews.models import SourcePost


def _post(text="OpenAI выпустила новую модель https://openai.com"):
    return SourcePost(post_id=1, url="https://t.me/ch/1", published_at="2026-12-10T08:00:00+00:00", text=text, photo_urls=[])


def test_obvious_ad_and_cyrillic_helpers():
    assert is_obvious_ad(_post("Курс по Python #реклама erid=2Vtzq")) is not None
    assert is_obvious_ad(_post("OpenAI выпустила модель")) is None
    assert has_cyrillic("Bản dịch sót chữ Привет") is True
    assert has_cyrillic("OpenAI ra mắt mô hình LLM mới") is False


def test_openrouter_fallback_on_429_and_code_fenced_json():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["model"])
        if body["model"] == "m1:free":
            return httpx.Response(429, json={"error": "rate_limited"})
        payload = '```json\n{"keep": true, "reason": "Global AI news", "category": "#LLM", "title_vi": "OpenAI ra mắt model mới", "body_vi": "Chi tiết tại https://openai.com"}\n```'
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = OpenRouterClient(settings, client).filter_and_translate(_post())

    assert calls == ["m1:free", "m2:free"]
    assert used == "m2:free"
    assert res.keep is True
    assert res.title_vi == "OpenAI ra mắt model mới"


def test_openrouter_rejects_cyrillic_leftover_and_raises_content_error():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = '{"keep": true, "reason": "ok", "category": "#AI", "title_vi": "Tin mới", "body_vi": "Sót tiếng Nga Привет"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ContentLLMError):
            OpenRouterClient(settings, client).filter_and_translate(_post())


def test_openrouter_all_429_raises_transient_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate_limited"})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TransientLLMError):
            OpenRouterClient(settings, client).filter_and_translate(_post())
```

- [ ] **Step 2: Run test to verify it fails**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_llm.py -v`
  - Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/mlnews/llm.py`**
  - `is_obvious_ad`: case-insensitive match for `#реклама`, `erid=`, `erid:`, `инн ` + `реклама` markers.
  - `has_cyrillic`: `bool(re.search(r"[\u0400-\u04FF]", text))`.
  - System prompt instructing strict JSON output (`keep`, `reason`, `category`, `title_vi`, `body_vi`), explicit Russia-local/ad rejection rules, global AI/ML retention rules, and natural Vietnamese technical translation preserving English AI/ML terms & URLs.
  - Endpoint: `https://openrouter.ai/api/v1/chat/completions` with `Authorization: Bearer <key>`.
  - Strip markdown fences (` ```json ... ``` `) before `LLMResult.model_validate_json`.
  - If `result.keep` is True: require non-empty `title_vi` & `body_vi` and `not has_cyrillic(title_vi + body_vi)`; otherwise treat as content failure and try next model.
  - If all models fail: raise `TransientLLMError` if any model failed transiently (`429`/`5xx`/timeout/transport), else `ContentLLMError`.

- [ ] **Step 4: Run tests & commit**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_llm.py -v`
  - Expected: PASS.
  - Commit: `git add src/mlnews/llm.py tests/test_llm.py && git commit -m "feat: add OpenRouter free LLM filter and translator with fallback"`

---

### Task 4: Telegram Bot Publisher & Formatter (`publisher.py`)

**Files:**
- Create: `src/mlnews/publisher.py`
- Test: `tests/test_publisher.py`

**Interfaces:**
- Consumes: `Settings` from `mlnews.config`, `SourcePost`, `LLMResult` from `mlnews.models`
- Produces:
  - `class TransientPublishError(Exception)` (network/timeout/`429`/`5xx`)
  - `class PermanentPublishError(Exception)` (Telegram `4xx` other than `429`)
  - `format_post_html(result: LLMResult, post: SourcePost, include_source_link: bool = True) -> str`
  - `split_text_chunks(html_text: str, limit: int = 4096) -> list[str]`
  - `class TelegramPublisher(settings: Settings, client: httpx.Client)` with `publish(result: LLMResult, post: SourcePost) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_publisher.py`**

```python
import httpx
import pytest
from mlnews.config import Settings
from mlnews.models import LLMResult, SourcePost
from mlnews.publisher import PermanentPublishError, TelegramPublisher, TransientPublishError, format_post_html, split_text_chunks


def _res(title="Tiêu đề <AI> & ML", body="Chi tiết O(n) < O(n^2) tại https://github.com/a/b"):
    return LLMResult(keep=True, reason="ok", category="#LLM", title_vi=title, body_vi=body)


def _post(photos=()):
    return SourcePost(post_id=5, url="https://t.me/ch/5", published_at="2026-12-10T08:00:00+00:00", text="raw", photo_urls=list(photos))


def test_format_post_html_escapes_special_chars_and_adds_source():
    out = format_post_html(_res(), _post(), include_source_link=True)
    assert "<b>Tiêu đề &lt;AI&gt; &amp; ML</b>" in out
    assert "O(n) &lt; O(n^2)" in out
    assert "#LLM" in out
    assert 'href="https://t.me/ch/5"' in out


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
        TelegramPublisher(settings, client).publish(_res(body=long_body), _post(photos=["https://cdn.example/1.jpg"]))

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

    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429, json={"ok": False, "error_code": 429}))) as c1:
        with pytest.raises(TransientPublishError):
            TelegramPublisher(settings, c1).publish(_res(), _post())

    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"ok": False, "error_code": 400}))) as c2:
        with pytest.raises(PermanentPublishError):
            TelegramPublisher(settings, c2).publish(_res(), _post())
```

- [ ] **Step 2: Run test to verify it fails**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_publisher.py -v`
  - Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/mlnews/publisher.py`**
  - Escape `title_vi`, `body_vi`, `category` with `html.escape` before wrapping title in `<b>...</b>` and source link in `<a href="...">Nguồn</a>`.
  - Download up to 10 photos via `client.get(url)`; if none succeed, fall back to text-only `sendMessage`.
  - If downloaded photos exist and `len(full_html) <= 1024`: send `sendPhoto` (1 photo) or `sendMediaGroup` (2–10 photos) with `full_html` as caption.
  - If downloaded photos exist and `len(full_html) > 1024`: send photo/album with short caption `f"<b>{html.escape(result.title_vi)}</b>"[:1024]`, then `sendMessage` for each chunk of `split_text_chunks(full_html, 4096)`.
  - Map HTTP/Telegram `429`, `5xx`, transport/timeout to `TransientPublishError`; other `4xx` to `PermanentPublishError`.

- [ ] **Step 4: Run tests & commit**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_publisher.py -v`
  - Expected: PASS.
  - Commit: `git add src/mlnews/publisher.py tests/test_publisher.py && git commit -m "feat: add Telegram Bot API publisher and safe HTML formatter"`

---

### Task 5: Pipeline Orchestrator & CLI (`pipeline.py`, `__main__.py`)

**Files:**
- Create: `src/mlnews/pipeline.py`, `src/mlnews/__main__.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `Settings`, `StateStore`, `fetch_posts_after`, `is_obvious_ad`, `OpenRouterClient`, `TransientLLMError`, `ContentLLMError`, `TelegramPublisher`, `TransientPublishError`, `PermanentPublishError`
- Produces:
  - `run_pipeline(settings: Settings, *, fetch_fn, llm, publisher, store: StateStore, dry_run: bool = False, max_posts: int | None = None, init_count: int = 0) -> dict`
  - CLI `python -m mlnews [--dry-run] [--max-posts N] [--init-count N]`

- [ ] **Step 1: Write failing tests in `tests/test_pipeline.py`**

```python
from pathlib import Path
from mlnews.config import Settings
from mlnews.llm import ContentLLMError, TransientLLMError
from mlnews.models import LLMResult, SourcePost
from mlnews.pipeline import run_pipeline
from mlnews.state import StateStore


def _posts(*ids):
    return [SourcePost(post_id=i, url=f"https://t.me/ch/{i}", published_at="2026-12-10T08:00:00+00:00", text=f"Post {i}", photo_urls=[]) for i in ids]


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def filter_and_translate(self, post):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, "m1:free"


class FakePublisher:
    def __init__(self):
        self.sent = []

    def publish(self, result, post):
        self.sent.append(post.post_id)


def test_first_run_anchors_without_publishing(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    llm = FakeLLM([])
    pub = FakePublisher()
    summary = run_pipeline(Settings(), fetch_fn=lambda last: _posts(10, 11, 12), llm=llm, publisher=pub, store=store)
    assert summary["anchored_at"] == 12
    assert store.load().last_post_id == 12
    assert llm.calls == 0 and pub.sent == []


def test_zero_new_posts_makes_no_llm_calls_and_no_state_write(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 50
    store.save(s)
    mtime_before = (tmp_path / "state.json").stat().st_mtime_ns

    llm = FakeLLM([])
    pub = FakePublisher()
    summary = run_pipeline(Settings(), fetch_fn=lambda last: [], llm=llm, publisher=pub, store=store)
    assert summary["fetched"] == 0
    assert llm.calls == 0
    assert (tmp_path / "state.json").stat().st_mtime_ns == mtime_before


def test_transient_error_halts_and_poison_pill_skips_after_3_runs(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    settings = Settings(max_retries_per_post=3)
    posts = _posts(11, 12)
    pub = FakePublisher()

    # Run 1 & 2: transient failure stops at 11 without advancing cursor
    for expected_retry in (1, 2):
        run_pipeline(settings, fetch_fn=lambda last: posts, llm=FakeLLM([TransientLLMError("429")]), publisher=pub, store=store)
        st = store.load()
        assert st.last_post_id == 10
        assert st.retry_counts["11"] == expected_retry

    # Run 3: hits max_retries_per_post -> marks 11 failed_skipped, advances to 12 and publishes 12
    llm3 = FakeLLM([ContentLLMError("bad json"), LLMResult(keep=True, reason="ok", category="#AI", title_vi="T12", body_vi="B12")])
    run_pipeline(settings, fetch_fn=lambda last: posts, llm=llm3, publisher=pub, store=store)
    st = store.load()
    assert st.last_post_id == 12
    assert pub.sent == [12]
    assert any(r.post_id == 11 and r.status == "failed_skipped" for r in st.recent_posts)


def test_dry_run_never_publishes_or_writes_state(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    llm = FakeLLM([LLMResult(keep=True, reason="ok", category="#AI", title_vi="T", body_vi="B")])
    pub = FakePublisher()
    summary = run_pipeline(Settings(), fetch_fn=lambda last: _posts(11), llm=llm, publisher=pub, store=store, dry_run=True)
    assert summary["published"] == 1
    assert pub.sent == []
    assert store.load().last_post_id == 10
```

- [ ] **Step 2: Run test to verify it fails**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_pipeline.py -v`
  - Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `src/mlnews/pipeline.py` and `src/mlnews/__main__.py`**
  - In `run_pipeline`:
    - Load state; if `state.last_post_id == 0`: fetch latest page; if `init_count == 0` and not `dry_run`, anchor `state.last_post_id = posts[-1].post_id`, save, and return summary. If `init_count > 0`, process only the last `init_count` posts.
    - For `state.last_post_id > 0`: fetch posts after `last_post_id`, slice to `max_posts or settings.max_posts_per_run`. If empty, return immediately without saving state.
    - Process sequentially: rule pre-filter (`is_obvious_ad` → skip), else `llm.filter_and_translate(post)`.
    - On `TransientLLMError` or `TransientPublishError`: call `retries = store.record_retry(state, post.post_id)`; if `retries >= settings.max_retries_per_post`, record `failed_skipped` and advance cursor, else save state (if not `dry_run`) and break loop immediately.
    - On `ContentLLMError` or `PermanentPublishError`: if `PermanentPublishError` → immediately record `failed_skipped` and advance cursor; if `ContentLLMError` → follow the same `max_retries_per_post` guard (skip & advance once count reaches 3).
  - In `__main__.py`: parse `--dry-run`, `--max-posts`, `--init-count`, validate required secrets (`OPENROUTER_API_KEY`; plus `TG_BOT_TOKEN` & `TARGET_CHANNEL_ID` when not `--dry-run`), run `run_pipeline`, print JSON summary to stdout.

- [ ] **Step 4: Run tests & commit**
  - Run: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest tests/test_pipeline.py -v`
  - Expected: PASS.
  - Commit: `git add src/mlnews/pipeline.py src/mlnews/__main__.py tests/test_pipeline.py && git commit -m "feat: add pipeline orchestrator and CLI entry point"`

---

### Task 6: GitHub Actions Workflow, Documentation & Full Verification

**Files:**
- Create: `.github/workflows/run.yml`
- Create: `README.md`
- Copy approved spec/plan into `docs/superpowers/specs/2026-12-10-mlnews-auto-design.md` and `docs/superpowers/plans/2026-12-10-mlnews-auto.md`

**Interfaces:**
- Consumes: CLI `python -m mlnews [--dry-run] [--max-posts N] [--init-count N]`

- [ ] **Step 1: Create `.github/workflows/run.yml`**
  - `schedule: cron: '*/30 * * * *'`
  - `workflow_dispatch` inputs: `dry_run` (boolean, default `false`), `max_posts` (string, default `8`), `init_count` (string, default `0`).
  - `permissions: contents: write`, `concurrency: { group: mlnews-auto, cancel-in-progress: false }`.
  - Steps: checkout → setup-python 3.12 with pip cache → `pip install -r requirements.txt && pip install --no-deps --no-build-isolation .` → run `python -m mlnews` passing flags from inputs → if not `dry_run` and `git status --porcelain state/state.json` is non-empty, commit & push `state/state.json` as `github-actions[bot]`.

- [ ] **Step 2: Create concise Vietnamese `README.md`**
  - 5-minute setup guide: create Telegram bot via `@BotFather` & add as Admin to channel, get OpenRouter API key, set GitHub Secrets (`OPENROUTER_API_KEY`, `TG_BOT_TOKEN`) and Variables (`TARGET_CHANNEL_ID`, optional `OPENROUTER_MODELS`), run local dry-run test, push to GitHub.

- [ ] **Step 3: Copy design doc & plan into `docs/superpowers/` and run full verification**
  - Run full test suite: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m pytest -v` → Expected: ALL PASS.
  - Run linter: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m ruff check .` → Expected: 0 errors.
  - Run CLI help check: `& "C:\Users\a\Desktop\Project\.tools\python\python.exe" -m mlnews --help` → Expected: exit 0 with flags `--dry-run`, `--max-posts`, `--init-count`.
  - Commit: `git add . && git commit -m "chore: add GitHub Actions workflow, README, and design docs"`
