"""Telegram public web preview (t.me/s/) scraper."""

from __future__ import annotations

import re

import httpx
from bs4 import BeautifulSoup, Tag

from .models import SourcePost

_BG_URL_RE = re.compile(r"background-image\s*:\s*url\(['\"]?(https?://[^'\")]+)['\"]?\)", re.IGNORECASE)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}


def _extract_text(text_el: Tag) -> str:
    """Extract readable text from a Telegram message while preserving line breaks, formatting, and URLs."""
    clone = BeautifulSoup(str(text_el), "html.parser")
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for code_el in clone.find_all("code"):
        if code_el.find_parent("pre") is not None:
            continue
        inner = code_el.get_text()
        if inner.strip():
            code_el.replace_with(f"`{inner.strip()}`")
    for bold_el in clone.find_all(["b", "strong"]):
        if bold_el.find_parent(class_="emoji") is not None:
            continue
        raw_text = bold_el.get_text()
        inner = raw_text.strip()
        if inner and any(ch.isalnum() for ch in inner):
            lead = " " if raw_text[:1].isspace() else ""
            trail = " " if raw_text[-1:].isspace() else ""
            bold_el.replace_with(f"{lead}**{inner}**{trail}")
    for anchor in clone.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        label = anchor.get_text(" ", strip=True)
        if href.startswith(("http://", "https://")) and href not in label:
            replacement = f"{label} ({href})" if label else href
            anchor.replace_with(replacement)
    raw = clone.get_text()
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _parse_page(html: str, channel: str) -> tuple[list[SourcePost], int | None]:
    """Parse all valid text posts and track the minimum message ID present on the page."""
    soup = BeautifulSoup(html, "html.parser")
    posts: list[SourcePost] = []
    min_id: int | None = None
    prefix = f"{channel}/"

    for msg in soup.select(".tgme_widget_message[data-post]"):
        data_post = str(msg.get("data-post", ""))
        if not data_post.startswith(prefix):
            continue
        id_part = data_post[len(prefix) :]
        if not id_part.isdigit():
            continue
        post_id = int(id_part)
        if min_id is None or post_id < min_id:
            min_id = post_id

        if msg.select_one(".tgme_widget_message_service_date"):
            continue

        text_node = None
        for candidate in msg.select(".tgme_widget_message_text"):
            if candidate.find_parent(class_="tgme_widget_message_reply") is None:
                text_node = candidate
                break
        if text_node is None:
            continue

        text = _extract_text(text_node)
        if not text:
            continue

        photo_urls: list[str] = []
        seen_photos: set[str] = set()
        for photo_el in msg.select(".tgme_widget_message_photo_wrap"):
            style = str(photo_el.get("style", ""))
            match = _BG_URL_RE.search(style)
            if match:
                url = match.group(1)
                if url not in seen_photos:
                    seen_photos.add(url)
                    photo_urls.append(url)

        time_el = msg.select_one("time[datetime]")
        published_at = str(time_el["datetime"]) if time_el and time_el.has_attr("datetime") else ""
        has_unsupported = bool(
            msg.select_one(
                ".tgme_widget_message_video_player, "
                ".tgme_widget_message_document_wrap, "
                ".tgme_widget_message_voice_player"
            )
        )

        posts.append(
            SourcePost(
                post_id=post_id,
                url=f"https://t.me/{channel}/{post_id}",
                published_at=published_at,
                text=text,
                photo_urls=photo_urls,
                has_unsupported_media=has_unsupported,
            )
        )

    return posts, min_id


def parse_channel_html(html: str, channel: str) -> list[SourcePost]:
    """Parse posts from a Telegram web preview HTML page, sorted by post_id ascending."""
    posts, _ = _parse_page(html, channel)
    return sorted(posts, key=lambda p: p.post_id)


def fetch_posts_after(
    client: httpx.Client,
    channel: str,
    last_post_id: int,
    max_pages: int = 3,
    timeout: float = 30.0,
) -> list[SourcePost]:
    """Fetch posts newer than last_post_id from t.me/s/{channel}, paginating backwards if needed."""
    collected: dict[int, SourcePost] = {}
    before: int | None = None

    for _ in range(max_pages):
        url = f"https://t.me/s/{channel}" if before is None else f"https://t.me/s/{channel}?before={before}"
        response = client.get(url, headers=_HEADERS, timeout=timeout, follow_redirects=True)
        response.raise_for_status()

        page_posts, min_id = _parse_page(response.text, channel)
        for post in page_posts:
            if post.post_id > last_post_id:
                collected[post.post_id] = post

        if last_post_id <= 0 or min_id is None or min_id <= last_post_id + 1:
            break
        if before is not None and min_id >= before:
            break
        before = min_id

    return [collected[pid] for pid in sorted(collected)]
