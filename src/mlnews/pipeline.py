"""End-to-end pipeline orchestrator for MLNews v2."""

from __future__ import annotations

import sys
from collections.abc import Callable

from .config import Settings
from .llm import ContentLLMError, TransientLLMError, is_obvious_ad
from .models import PostRecord, SourcePost
from .publisher import (
    PermanentPublishError,
    TransientPublishError,
    format_post_html,
    telegram_plain_length,
)
from .state import StateStore


def run_pipeline(
    settings: Settings,
    *,
    fetch_fn: Callable[[int], list[SourcePost]],
    llm,
    publisher,
    store: StateStore,
    dry_run: bool = False,
    max_posts: int | None = None,
    init_count: int = 0,
) -> dict:
    """Fetch new posts, filter/translate via OpenRouter, publish via Bot API, and persist state."""
    state = store.load()
    limit = max_posts if max_posts is not None else settings.max_posts_per_run

    summary: dict = {
        "dry_run": dry_run,
        "fetched": 0,
        "published": 0,
        "skipped": 0,
        "failed_skipped": 0,
        "halted": False,
        "halt_reason": "",
        "anchored_at": None,
        "last_post_id": state.last_post_id,
    }
    if dry_run:
        summary["previews"] = []

    def _checkpoint() -> None:
        if not dry_run:
            store.save(state)
            summary["last_post_id"] = state.last_post_id

    if state.last_post_id == 0:
        initial_posts = fetch_fn(0)
        summary["fetched"] = len(initial_posts)
        if not initial_posts:
            return summary
        if init_count <= 0:
            latest_id = initial_posts[-1].post_id
            summary["anchored_at"] = latest_id
            if not dry_run:
                state.last_post_id = latest_id
                state.retry_counts.clear()
                _checkpoint()
            return summary
        posts = initial_posts[-init_count:][:limit]
        if posts and not dry_run:
            state.last_post_id = max(0, posts[0].post_id - 1)
            _checkpoint()
    else:
        posts = fetch_fn(state.last_post_id)[:limit]
        summary["fetched"] = len(posts)
        if not posts:
            return summary

    for post in posts:
        ad_reason = is_obvious_ad(post)
        if ad_reason:
            store.record_result(
                state, PostRecord(post_id=post.post_id, status="skipped", reason=ad_reason)
            )
            summary["skipped"] += 1
            _checkpoint()
            print(f"[{post.post_id}] skipped ({ad_reason})", file=sys.stderr, flush=True)
            continue

        try:
            result, model_used = llm.filter_and_translate(post)
        except (TransientLLMError, ContentLLMError) as exc:
            retries = store.record_retry(state, post.post_id)
            if retries >= settings.max_retries_per_post:
                store.record_result(
                    state,
                    PostRecord(
                        post_id=post.post_id,
                        status="failed_skipped",
                        reason=f"MAX_RETRIES:{type(exc).__name__}:{str(exc)[:120]}",
                    ),
                )
                summary["failed_skipped"] += 1
                _checkpoint()
                print(f"[{post.post_id}] failed_skipped", file=sys.stderr, flush=True)
                continue
            _checkpoint()
            summary["halted"] = True
            summary["halt_reason"] = f"{type(exc).__name__}: {exc}"[:400]
            print(f"[{post.post_id}] halted: {summary['halt_reason']}", file=sys.stderr, flush=True)
            break

        if not result.keep:
            store.record_result(
                state,
                PostRecord(
                    post_id=post.post_id,
                    status="skipped",
                    reason=result.reason[:200],
                    model_used=model_used,
                ),
            )
            summary["skipped"] += 1
            _checkpoint()
            print(f"[{post.post_id}] skipped ({model_used})", file=sys.stderr, flush=True)
            continue

        if post.photo_urls and hasattr(llm, "condense_for_caption"):
            rendered = format_post_html(
                result,
                post,
                include_source_link=settings.include_source_link,
                target_channel_id=settings.target_channel_id,
                channel_tag=settings.channel_tag,
                source_channel=settings.source_channel,
            )
            if telegram_plain_length(rendered) > 1024:
                try:
                    condensed, condensed_model = llm.condense_for_caption(
                        result, post, max_chars=820
                    )
                    if condensed.title_vi.strip() and condensed.body_vi.strip():
                        result = condensed
                        model_used = condensed_model
                except (TransientLLMError, ContentLLMError):
                    pass

        if not dry_run:
            try:
                publisher.publish(result, post)
            except PermanentPublishError as exc:
                store.record_result(
                    state,
                    PostRecord(
                        post_id=post.post_id,
                        status="failed_skipped",
                        reason=str(exc)[:200],
                        model_used=model_used,
                    ),
                )
                summary["failed_skipped"] += 1
                _checkpoint()
                print(f"[{post.post_id}] failed_skipped ({exc})", file=sys.stderr, flush=True)
                continue
            except TransientPublishError as exc:
                retries = store.record_retry(state, post.post_id)
                if retries >= settings.max_retries_per_post:
                    store.record_result(
                        state,
                        PostRecord(
                            post_id=post.post_id,
                            status="failed_skipped",
                            reason=f"MAX_RETRIES:{str(exc)[:120]}",
                            model_used=model_used,
                        ),
                    )
                    summary["failed_skipped"] += 1
                    _checkpoint()
                    continue
                _checkpoint()
                summary["halted"] = True
                summary["halt_reason"] = f"{type(exc).__name__}: {exc}"[:400]
                print(f"[{post.post_id}] halted: {summary['halt_reason']}", file=sys.stderr, flush=True)
                break

        store.record_result(
            state,
            PostRecord(
                post_id=post.post_id,
                status="published",
                reason=result.reason[:200],
                model_used=model_used,
            ),
        )
        summary["published"] += 1
        if dry_run:
            summary["previews"].append(
                {
                    "post_id": post.post_id,
                    "category": result.category,
                    "title_vi": result.title_vi,
                    "model": model_used,
                }
            )
        _checkpoint()
        print(f"[{post.post_id}] published ({model_used})", file=sys.stderr, flush=True)

    return summary
