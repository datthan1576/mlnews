"""CLI entry point for `python -m mlnews`."""

from __future__ import annotations

import argparse
import json
import sys

import httpx

from .config import Settings
from .digest import run_digest
from .digest_sources import collect_digest_candidates, fetch_product_page_context
from .llm import LLMHub
from .pipeline import run_pipeline
from .publisher import TelegramPublisher
from .scraper import fetch_posts_after
from .state import DigestStateStore, StateStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mlnews",
        description=(
            "Crawl @ai_machinelearning_big_data, filter & translate via LLMHub, "
            "publish to Telegram."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="Do not publish or update state.json")
    parser.add_argument("--max-posts", type=int, default=None, help="Override MAX_POSTS_PER_RUN")
    parser.add_argument(
        "--init-count",
        type=int,
        default=0,
        help="On initial run (last_post_id=0), process N latest posts instead of only anchoring",
    )
    return parser


def build_digest_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mlnews digest",
        description="Spotlight one live Vibe-Coded product per hour to Telegram.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Do not publish or update digest_state.json")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run even if posted within the last 45 minutes",
    )
    return parser


def _validate_credentials(settings: Settings, *, dry_run: bool) -> int:
    if not settings.has_any_llm_key:
        print(
            "Error: Provide at least one of GEMINI_API_KEY, NVIDIA_API_KEY, or OPENROUTER_API_KEY.",
            file=sys.stderr,
        )
        return 2
    if not dry_run and (not settings.tg_bot_token or not settings.target_channel_id):
        print(
            "Error: TG_BOT_TOKEN and TARGET_CHANNEL_ID are required when not using --dry-run.",
            file=sys.stderr,
        )
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if raw_argv and raw_argv[0] == "digest":
        args = build_digest_parser().parse_args(raw_argv[1:])
        settings = Settings.from_env()
        if code := _validate_credentials(settings, dry_run=args.dry_run):
            return code
        store = DigestStateStore(settings.digest_state_path)
        with httpx.Client() as client:
            llm = LLMHub(settings, client)
            publisher = TelegramPublisher(settings, client)
            summary = run_digest(
                settings,
                fetch_fn=lambda seen, cache, meta_cache: collect_digest_candidates(
                    client,
                    rss_feeds=settings.digest_rss_feeds,
                    seen_urls=seen,
                    resolved_cache=cache,
                    resolved_meta_cache=meta_cache,
                    timeout=settings.request_timeout,
                ),
                page_fetch_fn=lambda item: fetch_product_page_context(
                    client,
                    item,
                    timeout=min(15.0, settings.request_timeout),
                ),
                llm=llm,
                publisher=publisher,
                store=store,
                dry_run=args.dry_run,
                force=args.force,
            )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.max_posts is not None and not (1 <= args.max_posts <= 50):
        parser.error("--max-posts must be between 1 and 50.")
    settings = Settings.from_env()
    if code := _validate_credentials(settings, dry_run=args.dry_run):
        return code

    store = StateStore(settings.state_path)
    with httpx.Client() as client:
        llm = LLMHub(settings, client)
        publisher = TelegramPublisher(settings, client)
        summary = run_pipeline(
            settings,
            fetch_fn=lambda last_id: fetch_posts_after(
                client,
                settings.source_channel,
                last_id,
                timeout=settings.request_timeout,
            ),
            llm=llm,
            publisher=publisher,
            store=store,
            dry_run=args.dry_run,
            max_posts=args.max_posts,
            init_count=max(0, args.init_count),
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
