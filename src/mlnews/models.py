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
    """Normalized candidate item for the hourly Vibe-Coded Product Spotlight."""

    title: str
    url: str
    source: str
    published_at: str = ""
    summary: str = ""
    score: int = 0
    tool_hint: str = ""


class ProductPageContext(BaseModel):
    """Extracted landing-page context for deep product analysis."""

    status: Literal["ok", "fallback_only", "dead", "transient_error"]
    page_title: str = ""
    page_description: str = ""
    page_excerpt: str = ""


class DigestState(BaseModel):
    """Persistent hourly spotlight state stored in state/digest_state.json."""

    last_digest_at: str = ""
    last_digest_date: str = ""
    updated_at: str = ""
    seen_urls: list[str] = Field(default_factory=list)
    resolved_detail_urls: dict[str, str] = Field(default_factory=dict)
    resolved_detail_meta: dict[str, dict[str, str]] = Field(default_factory=dict)
