"""Atomic JSON state persistence for MLNews v2."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .models import DigestState, PostRecord, State, utc_now_iso

MAX_RECENT_POSTS = 200
MAX_DIGEST_SEEN_URLS = 500
MAX_DIGEST_SEEN_TITLES = 200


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

    def record_run(
        self,
        state: DigestState,
        *,
        date_str: str,
        new_urls: list[str],
        new_titles: list[str] | None = None,
    ) -> None:
        """Update last_digest_date and append unique seen_urls/seen_titles capped at limits."""
        state.last_digest_date = date_str
        existing_urls = set(state.seen_urls)
        for url in new_urls:
            if url and url not in existing_urls:
                existing_urls.add(url)
                state.seen_urls.append(url)
        if len(state.seen_urls) > MAX_DIGEST_SEEN_URLS:
            state.seen_urls = state.seen_urls[-MAX_DIGEST_SEEN_URLS:]

        existing_titles = set(state.seen_titles)
        for title in new_titles or []:
            cleaned = title.strip()
            if cleaned and cleaned not in existing_titles:
                existing_titles.add(cleaned)
                state.seen_titles.append(cleaned)
        if len(state.seen_titles) > MAX_DIGEST_SEEN_TITLES:
            state.seen_titles = state.seen_titles[-MAX_DIGEST_SEEN_TITLES:]
