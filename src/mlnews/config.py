"""Environment configuration for MLNews v2."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
    "gemini-2.5-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
]

DEFAULT_NVIDIA_MODELS = [
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
]

DEFAULT_OPENROUTER_MODELS = [
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "openrouter/free",
]

DEFAULT_DIGEST_RSS_FEEDS = [
    "https://www.bensbites.com/feed",
    "https://www.latent.space/feed",
    "https://nathanonn.com/feed/",
    "https://simonwillison.net/atom/everything/",
    "https://thebootstrappedfounder.com/feed/",
]


def _parse_bool(raw: str, env_name: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    raise ValueError(f"{env_name} must be a boolean (true/false), got: {raw!r}")


def _parse_int(raw: str, env_name: str, minimum: int, maximum: int) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{env_name} must be an integer, got: {raw!r}") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"{env_name} must be between {minimum} and {maximum}, got: {value}")
    return value


@dataclass(slots=True)
class Settings:
    """Runtime settings loaded from environment variables or .env."""

    gemini_api_key: str = field(default="", repr=False)
    gemini_models: list[str] = field(default_factory=lambda: list(DEFAULT_GEMINI_MODELS))
    nvidia_api_key: str = field(default="", repr=False)
    nvidia_models: list[str] = field(default_factory=lambda: list(DEFAULT_NVIDIA_MODELS))
    openrouter_api_key: str = field(default="", repr=False)
    openrouter_models: list[str] = field(default_factory=lambda: list(DEFAULT_OPENROUTER_MODELS))
    tg_bot_token: str = field(default="", repr=False)
    target_channel_id: str = ""
    source_channel: str = "ai_machinelearning_big_data"
    channel_tag: str = ""
    max_posts_per_run: int = 8
    include_source_link: bool = True
    state_path: Path = Path("state/state.json")
    digest_state_path: Path = Path("state/digest_state.json")
    digest_rss_feeds: list[str] = field(default_factory=lambda: list(DEFAULT_DIGEST_RSS_FEEDS))
    request_timeout: float = 30.0
    max_retries_per_post: int = 3

    @property
    def has_any_llm_key(self) -> bool:
        """Return True when at least one LLM provider API key is configured."""
        return bool(self.gemini_api_key or self.nvidia_api_key or self.openrouter_api_key)

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings from .env (if present) and process environment."""
        load_dotenv(override=False)

        def _parse_models(env_name: str, defaults: list[str]) -> list[str]:
            raw = os.getenv(env_name, "").strip()
            if not raw:
                return list(defaults)
            parsed = [m.strip() for m in raw.split(",") if m.strip()]
            if not parsed:
                raise ValueError(f"{env_name} must not be empty.")
            return parsed

        gemini_models = _parse_models("GEMINI_MODELS", DEFAULT_GEMINI_MODELS)
        nvidia_models = _parse_models("NVIDIA_MODELS", DEFAULT_NVIDIA_MODELS)
        models = _parse_models("OPENROUTER_MODELS", DEFAULT_OPENROUTER_MODELS)
        digest_rss_feeds = _parse_models("DIGEST_RSS_FEEDS", DEFAULT_DIGEST_RSS_FEEDS)

        source = os.getenv("SOURCE_CHANNEL", "ai_machinelearning_big_data").strip().lstrip("@")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", source):
            raise ValueError(f"Invalid SOURCE_CHANNEL username: {source!r}")

        max_posts_raw = os.getenv("MAX_POSTS_PER_RUN", "").strip()
        max_posts = _parse_int(max_posts_raw, "MAX_POSTS_PER_RUN", 1, 50) if max_posts_raw else 8

        include_raw = os.getenv("INCLUDE_SOURCE_LINK", "").strip()
        include_source = _parse_bool(include_raw, "INCLUDE_SOURCE_LINK") if include_raw else True

        timeout_raw = os.getenv("REQUEST_TIMEOUT", "").strip()
        timeout = float(_parse_int(timeout_raw, "REQUEST_TIMEOUT", 5, 120)) if timeout_raw else 30.0

        retries_raw = os.getenv("MAX_RETRIES_PER_POST", "").strip()
        max_retries = _parse_int(retries_raw, "MAX_RETRIES_PER_POST", 1, 10) if retries_raw else 3

        state_raw = os.getenv("STATE_PATH", "").strip()
        state_path = Path(state_raw) if state_raw else Path("state/state.json")

        digest_state_raw = os.getenv("DIGEST_STATE_PATH", "").strip()
        digest_state_path = (
            Path(digest_state_raw) if digest_state_raw else Path("state/digest_state.json")
        )

        return cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_models=gemini_models,
            nvidia_api_key=os.getenv("NVIDIA_API_KEY", "").strip(),
            nvidia_models=nvidia_models,
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_models=models,
            tg_bot_token=os.getenv("TG_BOT_TOKEN", "").strip(),
            target_channel_id=os.getenv("TARGET_CHANNEL_ID", "").strip(),
            source_channel=source,
            channel_tag=os.getenv("CHANNEL_TAG", "").strip(),
            max_posts_per_run=max_posts,
            include_source_link=include_source,
            state_path=state_path,
            digest_state_path=digest_state_path,
            digest_rss_feeds=digest_rss_feeds,
            request_timeout=timeout,
            max_retries_per_post=max_retries,
        )
