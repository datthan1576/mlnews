"""Telegram Bot API publisher and safe HTML formatter."""

from __future__ import annotations

import html
import json
import re
import unicodedata

import httpx

from .config import Settings
from .models import LLMResult, SourcePost


class TransientPublishError(Exception):
    """Raised on temporary Telegram API or network failures (retryable)."""


class PermanentPublishError(Exception):
    """Raised when Telegram rejects a payload permanently (4xx non-429)."""


_USERNAME_RE = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{4,31})$")
_FENCED_CODE_RE = re.compile(r"```(?:[A-Za-z0-9_+-]+)?\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


def _markdown_to_telegram_html(text: str) -> str:
    """Convert lightweight Markdown (**bold**, *italic*, `code`, [link](url)) to Telegram HTML."""
    work = text.replace("\x00", "")
    tokens: list[str] = []

    def _stash(html_snippet: str) -> str:
        idx = len(tokens)
        tokens.append(html_snippet)
        return f"\x00MLN{idx}\x00"

    work = _FENCED_CODE_RE.sub(
        lambda m: _stash(f"<pre>{html.escape(m.group(1).strip(), quote=False)}</pre>"),
        work,
    )
    work = _INLINE_CODE_RE.sub(
        lambda m: _stash(f"<code>{html.escape(m.group(1), quote=False)}</code>"),
        work,
    )
    work = _MD_LINK_RE.sub(
        lambda m: _stash(
            f'<a href="{html.escape(m.group(2), quote=True)}">'
            f"{html.escape(m.group(1), quote=False)}</a>"
        ),
        work,
    )

    escaped = html.escape(work, quote=False)
    escaped = re.sub(r"^\*\s+", "• ", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"^#{1,3}\s+(.+)$", r"<b>\1</b>", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"\*\*((?:(?!\*\*)[^\n])+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(
        r"(?<!\w)\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?!\w)",
        r"<i>\1</i>",
        escaped,
    )

    for idx, snippet in enumerate(tokens):
        escaped = escaped.replace(f"\x00MLN{idx}\x00", snippet)
    return escaped


def _strip_source_channel_refs(text: str, source_channel: str) -> str:
    """Remove mentions and links pointing to the scraped source channel."""
    if not source_channel:
        return text.strip()
    escaped = re.escape(source_channel)
    cleaned = re.sub(
        rf"https?://(?:t\.me|telegram\.me)/(?:s/)?{escaped}(?:/\d+)?/?",
        "",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(rf"@{escaped}\b", "", cleaned, flags=re.IGNORECASE)
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _format_own_channel_source(target_channel_id: str, channel_tag: str) -> str:
    """Build own-channel attribution HTML without linking to the source channel."""
    raw = channel_tag.strip() or (
        target_channel_id.strip() if target_channel_id.strip().startswith("@") else ""
    )
    if not raw:
        return ""
    username_match = _USERNAME_RE.fullmatch(raw)
    if username_match:
        handle = username_match.group(1)
        return f'Nguồn: <a href="https://t.me/{handle}">@{handle}</a>'
    if raw.startswith(("http://", "https://")):
        escaped_url = html.escape(raw, quote=True)
        return f'Nguồn: <a href="{escaped_url}">{html.escape(raw, quote=False)}</a>'
    return f"Nguồn: {html.escape(raw, quote=False)}"


_CATEGORY_EMOJIS = {
    "#ai": "🤖",
    "#llm": "🧠",
    "#paper": "📄",
    "#opensource": "🚀",
    "#tools": "🛠️",
    "#data": "📊",
    "#mlops": "⚙️",
}


def _starts_with_emoji(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return False
    first = stripped[0]
    return unicodedata.category(first) == "So" or ord(first) >= 0x2600


def _prepare_title(
    title_vi: str, category: str, source_channel: str, default_emoji: str = "🤖"
) -> str:
    clean_title = _strip_source_channel_refs(title_vi, source_channel)
    clean_title = " ".join(clean_title.replace("**", "").replace("`", "").split())
    if clean_title and not _starts_with_emoji(clean_title):
        emoji = _CATEGORY_EMOJIS.get(category.strip().lower(), default_emoji)
        clean_title = f"{emoji} {clean_title}"
    return clean_title


def telegram_plain_length(html_text: str) -> int:
    """Measure Telegram message/caption length in UTF-16 code units excluding HTML tags."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", html_text))
    return len(plain.encode("utf-16-le")) // 2


def format_post_html(
    result: LLMResult,
    post: SourcePost,
    include_source_link: bool = True,
    *,
    target_channel_id: str = "",
    channel_tag: str = "",
    source_channel: str = "ai_machinelearning_big_data",
) -> str:
    """Format a translated post as safe Telegram HTML attributed to the target channel."""
    clean_title = _prepare_title(result.title_vi, result.category, source_channel)
    clean_body = _strip_source_channel_refs(result.body_vi, source_channel)
    title = html.escape(clean_title, quote=False)
    body = _markdown_to_telegram_html(clean_body)
    category = html.escape(result.category.strip(), quote=False)

    footer_parts: list[str] = []
    if category:
        footer_parts.append(category)
    if include_source_link:
        own_source = _format_own_channel_source(target_channel_id, channel_tag)
        if own_source:
            footer_parts.append(own_source)

    sections = [f"<b>{title}</b>", body]
    if footer_parts:
        sections.append(" | ".join(footer_parts))
    return "\n\n".join(part for part in sections if part)


def format_digest_html(
    result: LLMResult,
    *,
    include_source_link: bool = True,
    target_channel_id: str = "",
    channel_tag: str = "",
) -> str:
    """Format a daily AI Product & Vibe Coding digest as safe Telegram HTML."""
    clean_title = _prepare_title(
        result.title_vi, category="", source_channel="", default_emoji="💡"
    )
    title = html.escape(clean_title, quote=False)
    body = _markdown_to_telegram_html(result.body_vi.strip())
    category = html.escape((result.category or "#VibeCoding").strip(), quote=False)

    footer_parts = [category]
    if include_source_link:
        own_source = _format_own_channel_source(target_channel_id, channel_tag)
        if own_source:
            footer_parts.append(own_source)

    return "\n\n".join(part for part in [f"<b>{title}</b>", body, " | ".join(footer_parts)] if part)


def split_text_chunks(html_text: str, limit: int = 4096) -> list[str]:
    """Split formatted text into chunks no longer than `limit` characters."""
    if len(html_text) <= limit:
        return [html_text]

    chunks: list[str] = []
    current = ""
    for para in html_text.split("\n\n"):
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= limit:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        if len(para) <= limit:
            current = para
            continue

        for line in para.splitlines():
            line_candidate = f"{current}\n{line}" if current else line
            if len(line_candidate) <= limit:
                current = line_candidate
                continue
            if current:
                chunks.append(current)
                current = ""
            while len(line) > limit:
                split_at = line.rfind(" ", 0, limit)
                if split_at <= 0:
                    split_at = limit
                chunks.append(line[:split_at].rstrip())
                line = line[split_at:].lstrip()
            current = line

    if current:
        chunks.append(current)
    return chunks


def _safe_short_title(title_vi: str, limit: int = 1024) -> str:
    """Build a bold HTML title guaranteed to stay within Telegram caption limits."""
    raw = title_vi.strip()
    while raw:
        candidate = f"<b>{html.escape(raw, quote=False)}</b>"
        if len(candidate) <= limit:
            return candidate
        raw = raw[:-1]
    return ""


class TelegramPublisher:
    """Publishes translated text and photos to a Telegram channel via Bot API."""

    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        self.settings = settings
        self.client = client
        self.base_url = f"https://api.telegram.org/bot{settings.tg_bot_token}/"

    def _download_photos(self, urls: list[str]) -> list[bytes]:
        photos: list[bytes] = []
        for url in urls[:10]:
            try:
                resp = self.client.get(url, timeout=self.settings.request_timeout, follow_redirects=True)
            except httpx.TransportError:
                continue
            if resp.status_code == 200 and resp.content:
                photos.append(resp.content)
        return photos

    def _post_telegram(
        self,
        method: str,
        *,
        json_body: dict | None = None,
        data: dict | None = None,
        files: dict | None = None,
    ) -> None:
        try:
            if files is not None:
                resp = self.client.post(
                    self.base_url + method,
                    data=data,
                    files=files,
                    timeout=self.settings.request_timeout,
                )
            else:
                resp = self.client.post(
                    self.base_url + method,
                    json=json_body,
                    timeout=self.settings.request_timeout,
                )
        except httpx.TransportError as exc:
            raise TransientPublishError(f"TELEGRAM_TRANSPORT:{type(exc).__name__}") from exc

        if resp.status_code in {401, 403}:
            raise RuntimeError(f"Telegram bot auth/permission error ({resp.status_code}).")
        if resp.status_code == 429 or resp.status_code >= 500:
            raise TransientPublishError(f"TELEGRAM_HTTP_{resp.status_code}")

        try:
            payload = resp.json()
        except ValueError:
            if resp.status_code >= 400:
                raise PermanentPublishError(f"TELEGRAM_HTTP_{resp.status_code}") from None
            raise TransientPublishError("TELEGRAM_INVALID_JSON") from None

        if payload.get("ok") is True and resp.status_code == 200:
            return

        error_code = payload.get("error_code", resp.status_code)
        if error_code in {401, 403}:
            raise RuntimeError(f"Telegram bot auth/permission error ({error_code}).")
        if error_code == 429:
            raise TransientPublishError("TELEGRAM_RATE_LIMIT_429")
        if isinstance(error_code, int) and error_code >= 500:
            raise TransientPublishError(f"TELEGRAM_ERROR_{error_code}")
        raise PermanentPublishError(f"TELEGRAM_REJECTED_{error_code}")

    def _send_text(self, html_text: str) -> None:
        for chunk in split_text_chunks(html_text, limit=4096):
            self._post_telegram(
                "sendMessage",
                json_body={
                    "chat_id": self.settings.target_channel_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
            )

    def _send_photos(self, photos: list[bytes], caption: str) -> None:
        if len(photos) == 1:
            data = {"chat_id": self.settings.target_channel_id}
            if caption:
                data["caption"] = caption
                data["parse_mode"] = "HTML"
            self._post_telegram(
                "sendPhoto",
                data=data,
                files={"photo": ("photo.jpg", photos[0], "image/jpeg")},
            )
            return

        media = []
        files = {}
        for idx, content in enumerate(photos):
            field = f"photo{idx}"
            files[field] = (f"{field}.jpg", content, "image/jpeg")
            entry: dict[str, str] = {"type": "photo", "media": f"attach://{field}"}
            if idx == 0 and caption:
                entry["caption"] = caption
                entry["parse_mode"] = "HTML"
            media.append(entry)

        self._post_telegram(
            "sendMediaGroup",
            data={
                "chat_id": self.settings.target_channel_id,
                "media": json.dumps(media),
            },
            files=files,
        )

    def publish(self, result: LLMResult, post: SourcePost) -> None:
        """Publish a filtered & translated post (with optional photos) to the target channel."""
        full_html = format_post_html(
            result,
            post,
            include_source_link=self.settings.include_source_link,
            target_channel_id=self.settings.target_channel_id,
            channel_tag=self.settings.channel_tag,
            source_channel=self.settings.source_channel,
        )
        photos = self._download_photos(post.photo_urls) if post.photo_urls else []

        if not photos:
            self._send_text(full_html)
            return

        if telegram_plain_length(full_html) <= 1024:
            self._send_photos(photos, caption=full_html)
            return

        self._send_photos(photos, caption="")
        self._send_text(full_html)

    def publish_html(self, html_text: str) -> None:
        """Publish preformatted Telegram HTML directly as text message(s)."""
        self._send_text(html_text)
