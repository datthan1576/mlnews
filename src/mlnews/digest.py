"""Daily AI Product & Vibe Coding digest orchestrator."""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from .config import Settings
from .llm import ContentLLMError, TransientLLMError
from .models import DigestItem
from .publisher import format_digest_html
from .state import DigestStateStore

_VN_TZ = timezone(timedelta(hours=7))


def _vn_today_str() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d")


def run_digest(
    settings: Settings,
    *,
    fetch_fn: Callable[[set[str]], list[DigestItem]],
    llm,
    publisher,
    store: DigestStateStore,
    dry_run: bool = False,
    force: bool = False,
    today_str: str | None = None,
) -> dict:
    """Collect AI product & Vibe Coding ideas, summarize into 1 post, and publish."""
    date_str = today_str or _vn_today_str()
    state = store.load()

    summary: dict = {
        "dry_run": dry_run,
        "date": date_str,
        "candidates": 0,
        "published": False,
        "skipped_reason": "",
        "model": "",
        "halted": False,
        "halt_reason": "",
    }

    if not force and not dry_run and state.last_digest_date == date_str:
        summary["skipped_reason"] = "ALREADY_PUBLISHED_TODAY"
        return summary

    sig = inspect.signature(fetch_fn)
    if len(sig.parameters) >= 2:
        candidates = fetch_fn(set(state.seen_urls), set(state.seen_titles))
    else:
        candidates = fetch_fn(set(state.seen_urls))
    summary["candidates"] = len(candidates)
    if not candidates:
        summary["skipped_reason"] = "NO_NEW_CANDIDATES"
        return summary

    try:
        result, model_used = llm.summarize_digest(candidates)
    except (TransientLLMError, ContentLLMError) as exc:
        summary["halted"] = True
        summary["halt_reason"] = f"{type(exc).__name__}: {exc}"[:400]
        print(f"[digest] halted: {summary['halt_reason']}", file=sys.stderr, flush=True)
        return summary

    summary["model"] = model_used
    if not result.keep:
        summary["skipped_reason"] = "FILTERED_OUT"
        if not dry_run:
            store.record_run(
                state,
                date_str=date_str,
                new_urls=[c.url for c in candidates],
                new_titles=[c.title for c in candidates],
            )
            store.save(state)
        return summary

    html_text = format_digest_html(
        result,
        include_source_link=settings.include_source_link,
        target_channel_id=settings.target_channel_id,
        channel_tag=settings.channel_tag,
    )
    if dry_run:
        summary["preview_title"] = result.title_vi
        summary["preview_html_len"] = len(html_text)
    else:
        publisher.publish_html(html_text)
        store.record_run(
            state,
            date_str=date_str,
            new_urls=[c.url for c in candidates],
            new_titles=[c.title for c in candidates],
        )
        store.save(state)

    summary["published"] = True
    return summary
