"""Hourly Vibe-Coded Product Spotlight orchestrator."""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime

from .config import Settings
from .llm import ContentLLMError, TransientLLMError
from .models import DigestItem, ProductPageContext, utc_now_iso
from .publisher import PermanentPublishError, TransientPublishError, format_digest_html
from .state import DigestStateStore

MIN_DIGEST_INTERVAL_MINUTES = 45
MAX_CANDIDATES_PER_RUN = 3


def run_digest(
    settings: Settings,
    *,
    fetch_fn: Callable[
        [set[str], dict[str, str], dict[str, dict[str, str]]],
        tuple[list[DigestItem], dict[str, str], dict[str, dict[str, str]]],
    ],
    page_fetch_fn: Callable[[DigestItem], ProductPageContext],
    llm,
    publisher,
    store: DigestStateStore,
    dry_run: bool = False,
    force: bool = False,
    now: datetime | None = None,
) -> dict:
    """Pick one live Vibe-Coded product, enrich from its landing page, and publish."""
    current = now or datetime.now(UTC)
    checked_at = current.astimezone(UTC).replace(microsecond=0).isoformat()
    state = store.load()

    summary: dict = {
        "dry_run": dry_run,
        "checked_at": checked_at,
        "candidates": 0,
        "tried": 0,
        "published": False,
        "selected_url": "",
        "skipped_reason": "",
        "model": "",
        "halted": False,
        "halt_reason": "",
    }

    if not force and not dry_run and store.is_too_soon(
        state, now=current, min_interval_minutes=MIN_DIGEST_INTERVAL_MINUTES
    ):
        summary["skipped_reason"] = "TOO_SOON"
        return summary

    candidates, new_resolved, new_meta = fetch_fn(
        set(state.seen_urls),
        dict(state.resolved_detail_urls),
        dict(state.resolved_detail_meta),
    )
    summary["candidates"] = len(candidates)
    if not candidates:
        if not dry_run and (new_resolved or new_meta):
            store.record_run(state, resolved_details=new_resolved, resolved_meta=new_meta)
            store.save(state)
        summary["skipped_reason"] = "NO_NEW_CANDIDATES"
        return summary

    rejected_urls: list[str] = []

    def _checkpoint_partial() -> None:
        if not dry_run and (rejected_urls or new_resolved or new_meta):
            store.record_run(
                state,
                rejected_urls=rejected_urls,
                resolved_details=new_resolved,
                resolved_meta=new_meta,
            )
            store.save(state)

    for candidate in candidates[:MAX_CANDIDATES_PER_RUN]:
        summary["tried"] += 1
        page = page_fetch_fn(candidate)
        if page.status == "dead":
            rejected_urls.append(candidate.url)
            continue
        if page.status == "transient_error":
            continue

        try:
            result, model_used = llm.summarize_digest(candidate, page)
        except (TransientLLMError, ContentLLMError) as exc:
            _checkpoint_partial()
            summary["halted"] = True
            summary["halt_reason"] = f"{type(exc).__name__}: {exc}"[:400]
            print(f"[digest] halted: {summary['halt_reason']}", file=sys.stderr, flush=True)
            return summary

        if not result.keep:
            rejected_urls.append(candidate.url)
            continue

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
            try:
                publisher.publish_html(html_text)
            except (TransientPublishError, PermanentPublishError) as exc:
                _checkpoint_partial()
                summary["halted"] = True
                summary["halt_reason"] = f"{type(exc).__name__}: {exc}"[:400]
                print(f"[digest] halted: {summary['halt_reason']}", file=sys.stderr, flush=True)
                return summary
            store.record_run(
                state,
                published_url=candidate.url,
                rejected_urls=rejected_urls,
                resolved_details=new_resolved,
                resolved_meta=new_meta,
                published_at=utc_now_iso() if now is None else checked_at,
            )
            store.save(state)

        summary["model"] = model_used
        summary["selected_url"] = candidate.url
        summary["published"] = True
        return summary

    _checkpoint_partial()
    summary["skipped_reason"] = "FILTERED_OUT"
    return summary
