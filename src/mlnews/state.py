"""Atomic JSON state persistence for MLNews v2."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .models import DigestState, PostRecord, State, utc_now_iso

MAX_RECENT_POSTS = 200
MAX_DIGEST_SEEN_URLS = 1000
MAX_DETAIL_CACHE = 500


def _atomic_write_text(path: Path, payload: str) -> None:
    """Atomically write UTF-8 text to path via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


class StateStore:
    """Manages loading, updating, and atomically saving State."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> State:
        """Load state from disk, returning an empty State if absent."""
        if not self.path.exists():
            return State()
        raw = self.path.read_text(encoding="utf-8").strip()
        if not raw:
            return State()
        return State.model_validate_json(raw)

    def save(self, state: State) -> None:
        """Atomically persist state JSON to disk."""
        state.updated_at = utc_now_iso()
        _atomic_write_text(self.path, state.model_dump_json(indent=2) + "\n")

    def record_retry(self, state: State, post_id: int) -> int:
        """Increment and return the retry count for a post ID."""
        key = str(post_id)
        count = state.retry_counts.get(key, 0) + 1
        state.retry_counts[key] = count
        return count

    def record_result(
        self, state: State, record: PostRecord, advance_cursor: bool = True
    ) -> None:
        """Record terminal outcome for a post, clear retries, and cap recent history."""
        state.retry_counts.pop(str(record.post_id), None)
        if advance_cursor and record.post_id > state.last_post_id:
            state.last_post_id = record.post_id
        state.recent_posts.append(record)
        if len(state.recent_posts) > MAX_RECENT_POSTS:
            state.recent_posts = state.recent_posts[-MAX_RECENT_POSTS:]


class DigestStateStore:
    """Manages loading, updating, and atomically saving DigestState."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> DigestState:
        """Load digest state from disk, returning an empty DigestState if absent."""
        if not self.path.exists():
            return DigestState()
        raw = self.path.read_text(encoding="utf-8").strip()
        if not raw:
            return DigestState()
        return DigestState.model_validate_json(raw)

    def save(self, state: DigestState) -> None:
        """Atomically persist digest state JSON to disk."""
        state.updated_at = utc_now_iso()
        _atomic_write_text(self.path, state.model_dump_json(indent=2) + "\n")

    def is_too_soon(
        self,
        state: DigestState,
        *,
        now: datetime | None = None,
        min_interval_minutes: int = 45,
    ) -> bool:
        """Return True if a spotlight post was published within `min_interval_minutes`."""
        raw = state.last_digest_at.strip()
        if not raw:
            return False
        try:
            last_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return False
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=UTC)
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        return (current - last_dt) < timedelta(minutes=min_interval_minutes)

    def record_run(
        self,
        state: DigestState,
        *,
        published_url: str | None = None,
        rejected_urls: list[str] | None = None,
        resolved_details: dict[str, str] | None = None,
        resolved_meta: dict[str, dict[str, str]] | None = None,
        published_at: str | None = None,
    ) -> None:
        """Update seen_urls, detail URL/meta caches, and last_digest_at (only on publish)."""
        existing = set(state.seen_urls)
        for url in [*(rejected_urls or []), *([published_url] if published_url else [])]:
            if url and url not in existing:
                existing.add(url)
                state.seen_urls.append(url)
        if len(state.seen_urls) > MAX_DIGEST_SEEN_URLS:
            state.seen_urls = state.seen_urls[-MAX_DIGEST_SEEN_URLS:]

        if resolved_details:
            for detail_url, product_url in resolved_details.items():
                if not detail_url:
                    continue
                state.resolved_detail_urls.pop(detail_url, None)
                state.resolved_detail_urls[detail_url] = product_url
            if len(state.resolved_detail_urls) > MAX_DETAIL_CACHE:
                trimmed = list(state.resolved_detail_urls.items())[-MAX_DETAIL_CACHE:]
                state.resolved_detail_urls = dict(trimmed)

        if resolved_meta:
            for detail_url, meta in resolved_meta.items():
                if not detail_url:
                    continue
                state.resolved_detail_meta.pop(detail_url, None)
                state.resolved_detail_meta[detail_url] = meta
            if len(state.resolved_detail_meta) > MAX_DETAIL_CACHE:
                trimmed_meta = list(state.resolved_detail_meta.items())[-MAX_DETAIL_CACHE:]
                state.resolved_detail_meta = dict(trimmed_meta)

        if published_url:
            state.last_digest_at = published_at or utc_now_iso()
