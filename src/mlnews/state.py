"""Atomic JSON state persistence for MLNews v2."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .models import PostRecord, State, utc_now_iso

MAX_RECENT_POSTS = 200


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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = state.model_dump_json(indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".state-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, self.path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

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
