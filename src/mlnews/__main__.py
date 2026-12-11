"""CLI entry point for `python -m mlnews`."""

from __future__ import annotations

import argparse
import json
import sys

import httpx

from .config import Settings
from .llm import LLMHub
from .pipeline import run_pipeline
from .publisher import TelegramPublisher
from .scraper import fetch_posts_after
from .state import StateStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mlnews",
        description=(
            "Crawl @ai_machinelearning_big_data, filter & translate via OpenRouter, "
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_posts is not None and not (1 <= args.max_posts <= 50):
        parser.error("--max-posts must be between 1 and 50.")
    settings = Settings.from_env()

    if not settings.has_any_llm_key:
        print(
            "Error: Provide at least one of GEMINI_API_KEY, NVIDIA_API_KEY, or OPENROUTER_API_KEY.",
            file=sys.stderr,
        )
        return 2
    if not args.dry_run and (not settings.tg_bot_token or not settings.target_channel_id):
        print(
            "Error: TG_BOT_TOKEN and TARGET_CHANNEL_ID are required when not using --dry-run.",
            file=sys.stderr,
        )
        return 2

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
