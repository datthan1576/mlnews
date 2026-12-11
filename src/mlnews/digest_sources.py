"""Multi-source fetcher (Hacker News, GitHub, RSS/Atom) for MLNews Daily Digest."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from .models import DigestItem

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
_HEADERS = {"User-Agent": "MLNews-Digest/2.0"}


_TRACKING_PARAMS = {"ref", "source", "fbclid", "gclid", "mc_cid", "mc_eid"}


def normalize_url(url: str) -> str:
    """Canonicalize URL by stripping www., trailing slash, and tracking query parameters."""
    raw = url.strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    return urlunparse((scheme, netloc, path, "", urlencode(kept_query), ""))


def normalize_title(title: str) -> str:
    """Normalize product/article title for cross-source deduplication."""
    stripped = re.sub(r"^show\s+hn\s*:\s*", "", title.strip(), flags=re.IGNORECASE)
    return " ".join(re.findall(r"[a-z0-9]+", stripped.lower()))


def _clean_html_summary(raw: str, max_len: int = 400) -> str:
    if not raw:
        return ""
    text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(node: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in node:
        if _local(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _local(child.tag) != "link":
            continue
        href = str(child.attrib.get("href", "")).strip()
        if not href:
            continue
        rel = str(child.attrib.get("rel", "alternate")).lower()
        if rel == "alternate":
            return href
        if not fallback:
            fallback = href
    return fallback


def fetch_hn_items(
    client: httpx.Client,
    *,
    hours: int = 36,
    min_points: int = 15,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Fetch recent Show HN and AI/Vibe Coding stories from Hacker News Algolia API."""
    since_ts = int((datetime.now(UTC) - timedelta(hours=hours)).timestamp())
    queries = [
        {
            "tags": "show_hn",
            "numericFilters": f"created_at_i>{since_ts},points>={min_points}",
            "hitsPerPage": 15,
        },
        {
            "query": "vibe coding",
            "tags": "story",
            "numericFilters": f"created_at_i>{since_ts},points>={min_points}",
            "hitsPerPage": 10,
        },
        {
            "query": "ai agent",
            "tags": "story",
            "numericFilters": f"created_at_i>{since_ts},points>={min_points}",
            "hitsPerPage": 10,
        },
    ]
    items: list[DigestItem] = []
    for params in queries:
        try:
            resp = client.get(HN_SEARCH_URL, params=params, headers=_HEADERS, timeout=timeout)
            resp.raise_for_status()
            hits = resp.json().get("hits", [])
        except (httpx.HTTPError, ValueError):
            continue
        for hit in hits:
            points = int(hit.get("points") or 0)
            if points < min_points:
                continue
            object_id = str(hit.get("objectID") or "").strip()
            url = str(hit.get("url") or "").strip() or f"https://news.ycombinator.com/item?id={object_id}"
            title = str(hit.get("title") or "").strip()
            if not title or not url:
                continue
            items.append(
                DigestItem(
                    title=title,
                    url=url,
                    source="Hacker News",
                    published_at=str(hit.get("created_at") or ""),
                    summary=_clean_html_summary(str(hit.get("story_text") or "")),
                    score=points,
                )
            )
    return items


def fetch_github_repos(
    client: httpx.Client,
    *,
    days: int = 14,
    min_stars: int = 50,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Fetch trending newly created AI/agent/MCP/vibe-coding repositories from GitHub."""
    since_date = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%d")
    query = f'(vibe-coding OR "ai agent" OR mcp OR cursor) stars:>={min_stars} created:>={since_date}'
    try:
        resp = client.get(
            GITHUB_SEARCH_URL,
            params={"q": query, "sort": "stars", "order": "desc", "per_page": 10},
            headers={**_HEADERS, "Accept": "application/vnd.github+json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        repos = resp.json().get("items", [])
    except (httpx.HTTPError, ValueError):
        return []

    items: list[DigestItem] = []
    for repo in repos:
        url = str(repo.get("html_url") or "").strip()
        name = str(repo.get("full_name") or "").strip()
        if not url or not name:
            continue
        stars = int(repo.get("stargazers_count") or 0)
        lang = str(repo.get("language") or "").strip()
        desc = str(repo.get("description") or "").strip()
        summary = f"[{lang}, {stars}★] {desc}" if lang else f"[{stars}★] {desc}"
        items.append(
            DigestItem(
                title=name,
                url=url,
                source="GitHub",
                published_at=str(repo.get("created_at") or ""),
                summary=summary[:400],
                score=stars,
            )
        )
    return items


def parse_feed_xml(xml_text: str, feed_url: str, max_items: int = 4) -> list[DigestItem]:
    """Parse RSS 2.0 or Atom XML feed text into normalized DigestItem entries."""
    root = ET.fromstring(xml_text)
    source_host = urlparse(feed_url).netloc.removeprefix("www.") or "RSS"
    items: list[DigestItem] = []

    if _local(root.tag) == "feed":
        source_title = _child_text(root, "title") or source_host
        for entry in root:
            if _local(entry.tag) != "entry":
                continue
            title = _child_text(entry, "title")
            url = _atom_link(entry)
            if not title or not url:
                continue
            summary = _clean_html_summary(_child_text(entry, "summary", "content"))
            published = _child_text(entry, "published", "updated")
            items.append(
                DigestItem(
                    title=title,
                    url=url,
                    source=source_title,
                    published_at=published,
                    summary=summary,
                    score=25,
                )
            )
            if len(items) >= max_items:
                break
        return items

    channel = next((c for c in root if _local(c.tag) == "channel"), root)
    source_title = _child_text(channel, "title") or source_host
    for node in channel:
        if _local(node.tag) != "item":
            continue
        title = _child_text(node, "title")
        url = _child_text(node, "link")
        if not title or not url:
            continue
        summary = _clean_html_summary(_child_text(node, "description", "encoded"))
        published = _child_text(node, "pubDate", "date")
        items.append(
            DigestItem(
                title=title,
                url=url,
                source=source_title,
                published_at=published,
                summary=summary,
                score=25,
            )
        )
        if len(items) >= max_items:
            break
    return items


def fetch_rss_items(
    client: httpx.Client,
    rss_feeds: list[str],
    *,
    max_per_feed: int = 4,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Fetch recent entries across configured RSS/Atom feeds, ignoring broken feeds."""
    items: list[DigestItem] = []
    for feed_url in rss_feeds:
        try:
            resp = client.get(feed_url, headers=_HEADERS, timeout=timeout, follow_redirects=True)
            resp.raise_for_status()
            items.extend(parse_feed_xml(resp.text, feed_url, max_items=max_per_feed))
        except (httpx.HTTPError, ET.ParseError, ValueError):
            continue
    return items


def collect_digest_candidates(
    client: httpx.Client,
    *,
    rss_feeds: list[str],
    seen_urls: set[str] | None = None,
    seen_titles: set[str] | None = None,
    limit: int = 30,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Collect, deduplicate, and rank candidate items from HN, GitHub, and RSS feeds."""
    seen_norm_urls = {normalize_url(u) for u in (seen_urls or set()) if normalize_url(u)}
    seen_norm_titles = {normalize_title(t) for t in (seen_titles or set()) if normalize_title(t)}
    raw_items: list[DigestItem] = []
    raw_items.extend(fetch_hn_items(client, timeout=timeout))
    raw_items.extend(fetch_github_repos(client, timeout=timeout))
    raw_items.extend(fetch_rss_items(client, rss_feeds, timeout=timeout))

    unique: list[DigestItem] = []
    for item in raw_items:
        norm_url = normalize_url(item.url)
        norm_title = normalize_title(item.title)
        if not norm_url or norm_url in seen_norm_urls:
            continue
        if norm_title and norm_title in seen_norm_titles:
            continue
        seen_norm_urls.add(norm_url)
        if norm_title:
            seen_norm_titles.add(norm_title)
        unique.append(item)

    unique.sort(key=lambda x: (x.score, x.published_at), reverse=True)
    return unique[:limit]
