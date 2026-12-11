# MLNews Daily Digest Implementation Plan

**Goal:** Add `python -m mlnews digest` and `.github/workflows/digest.yml` to curate and publish one daily Vietnamese AI Product & Vibe Coding digest post (4–6 ideas) to `@AIVN_NEWS` at 08:00 ICT (and on manual `workflow_dispatch`).

**Spec:** `C:\Users\a\.gemini\antigravity\brain\5cdb9cd2-e445-4621-b1e2-a64c38dbb749\digest_design.md`

---

### Task 1: Config, Digest Models & State Store (`config.py`, `models.py`, `state.py`)
- Add `DigestItem`, `DigestState(last_digest_date: str = "", seen_urls: list[str] = [])` to `models.py` and `DigestStateStore` (atomic save, cap `seen_urls` at 300) to `state.py`.
- Add `DEFAULT_DIGEST_RSS_FEEDS`, `digest_rss_feeds`, and `digest_state_path` (`state/digest_state.json`) to `Settings` in `config.py`.
- Create initial `state/digest_state.json`.
- TDD tests in `tests/test_digest.py`.

### Task 2: Multi-Source Fetcher (`digest_sources.py`)
- Implement `fetch_hn_items(client, ...)`, `fetch_github_repos(client, ...)`, `fetch_rss_items(client, feeds, ...)` (using stdlib `xml.etree.ElementTree` + `BeautifulSoup` fallback for HTML summaries — no extra dependency needed!), and `collect_digest_candidates(...)` (resilient per-source error handling, deduplicate by URL against `seen_urls`, cap at top 20 candidates).
- TDD unit tests with `httpx.MockTransport` for HN JSON, GitHub JSON, RSS 2.0 & Atom XML, and partial source failures.

### Task 3: Digest Summarizer, Formatter & Runner (`llm.py`, `publisher.py`, `digest.py`)
- Add `LLMHub.summarize_digest(items)` using a dedicated Vietnamese Daily Digest prompt (strictly accented Vietnamese, non-Latin guard, 4–6 structured ideas with Markdown `**bold**` and `[link](url)`).
- Add `format_digest_html(...)` and `TelegramPublisher.publish_html(html_text)` in `publisher.py` (reusing `_markdown_to_telegram_html`, `split_text_chunks`, `_format_own_channel_source`).
- Implement `run_digest(...)` in `digest.py` (same-day guard in `Asia/Ho_Chi_Minh` `UTC+7` unless `force=True` or `dry_run=True`, updates `last_digest_date` & `seen_urls`).
- TDD unit tests in `tests/test_digest.py`.

### Task 4: CLI Subcommand, Workflow & Documentation (`__main__.py`, `.github/workflows/digest.yml`, `README.md`)
- Update `__main__.py` so `python -m mlnews` remains backwards compatible with existing flags while supporting `python -m mlnews digest [--dry-run] [--force]`.
- Add `.github/workflows/digest.yml` (`cron: '0 1 * * *'` + `workflow_dispatch` with `dry_run` and `force`), commit `state/digest_state.json`.
- Copy spec/plan into `docs/superpowers/`, run full `pytest -v` and `ruff check .`, commit, and push to `origin/main`.
