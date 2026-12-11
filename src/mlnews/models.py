"""Data models for MLNews v2."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class SourcePost(BaseModel):
    """Normalized post extracted from Telegram public web preview."""

    post_id: int
    url: str
    published_at: str = ""
    text: str
    photo_urls: list[str] = Field(default_factory=list)
    has_unsupported_media: bool = False


class LLMResult(BaseModel):
    """Structured output returned by OpenRouter filter + translation prompt."""

    keep: bool
    reason: str = ""
    category: str = ""
    title_vi: str = ""
    body_vi: str = ""


class PostRecord(BaseModel):
    """Compact audit record persisted inside state.json."""

    post_id: int
    status: Literal["published", "skipped", "failed_skipped"]
    reason: str = ""
    model_used: str = ""
    processed_at: str = Field(default_factory=utc_now_iso)


class State(BaseModel):
    """Persistent relay state stored in state/state.json."""

    last_post_id: int = 0
    updated_at: str = ""
    retry_counts: dict[str, int] = Field(default_factory=dict)
    recent_posts: list[PostRecord] = Field(default_factory=list)


class DigestItem(BaseModel):
    """Normalized candidate item for the daily AI product & Vibe Coding digest."""

    title: str
    url: str
    source: str
    published_at: str = ""
    summary: str = ""
    score: int = 0


class DigestState(BaseModel):
    """Persistent daily digest state stored in state/digest_state.json."""

    last_digest_date: str = ""
    updated_at: str = ""
    seen_urls: list[str] = Field(default_factory=list)
    seen_titles: list[str] = Field(default_factory=list)
