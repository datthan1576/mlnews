"""Multi-source live product fetcher for MLNews Hourly Vibe-Coded Product Spotlight."""

from __future__ import annotations

import itertools
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .models import DigestItem, ProductPageContext

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
VIBECODEDAPPS_JSON_URL = "https://vibecodedapps.dev/apps.json"
LOVABLE_LIST_URL = "https://madewithlovable.com/projects"
BOLT_LIST_URL = "https://madewithbolt.com"
VIBBLE_LIST_URL = "https://vibblelaunch.com/browse"

_HEADERS = {"User-Agent": "MLNews-Spotlight/2.0 (https://t.me/AIVN_NEWS)"}

_CODE_OR_BLOG_HOSTS = {
    "github.com",
    "gitlab.com",
    "bitbucket.org",
    "npmjs.com",
    "pypi.org",
    "arxiv.org",
    "news.ycombinator.com",
    "medium.com",
    "substack.com",
}

_SHOWCASE_AND_SOCIAL_HOSTS = _CODE_OR_BLOG_HOSTS | {
    "madewithlovable.com",
    "madewithbolt.com",
    "vibblelaunch.com",
    "vibecodedapps.dev",
    "lovable.dev",
    "bolt.new",
    "v0.dev",
    "v0.app",
    "replit.com",
    "x.com",
    "twitter.com",
    "facebook.com",
    "linkedin.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "discord.gg",
    "discord.com",
    "reddit.com",
    "t.me",
    "plausible.io",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "w3.org",
    "schema.org",
}


def _host_matches(host: str, domain_set: set[str]) -> bool:
    clean = host.lower().removeprefix("www.")
    return any(clean == d or clean.endswith("." + d) for d in domain_set)


def is_product_url(url: str) -> bool:
    """Return True if URL points to HTTP(S) host other than OSS/code/blog aggregators."""
    raw = url.strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return not _host_matches(parsed.netloc, _CODE_OR_BLOG_HOSTS)


def _is_external_product_link(url: str) -> bool:
    raw = url.strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return not _host_matches(parsed.netloc, _SHOWCASE_AND_SOCIAL_HOSTS)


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


def _extract_meta_description(soup: BeautifulSoup) -> str:
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            text = re.sub(r"\s+", " ", str(tag["content"])).strip()
            if text:
                return text[:400]
    return ""


def _extract_detail_product_url(soup: BeautifulSoup) -> str:
    """Pick the primary outbound product link from a showcase detail page."""
    fallback = ""
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not _is_external_product_link(href):
            continue
        label = anchor.get_text(" ", strip=True).lower()
        if any(k in label for k in ("visit", "website", "live", "launch", "open", "try", "demo")):
            return href
        if label.startswith(("http://", "https://")):
            return href
        if not fallback:
            fallback = href
    return fallback


def fetch_vibecodedapps_items(
    client: httpx.Client,
    *,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Fetch live vibe-coded products from vibecodedapps.dev/apps.json."""
    try:
        resp = client.get(VIBECODEDAPPS_JSON_URL, headers=_HEADERS, timeout=timeout, follow_redirects=True)
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return []

    apps = payload.get("apps", []) if isinstance(payload, dict) else []
    items: list[DigestItem] = []
    for app in apps:
        if not isinstance(app, dict):
            continue
        if str(app.get("link_status", "")).lower() != "live":
            continue
        title = str(app.get("name") or "").strip()
        url = str(app.get("url") or "").strip()
        if not title or not is_product_url(url):
            continue
        desc = str(app.get("description") or "").strip()
        category = str(app.get("category") or "").strip()
        summary = f"[{category}] {desc}".strip() if category else desc
        items.append(
            DigestItem(
                title=title,
                url=url,
                source="VibeCodedApps",
                summary=summary[:400],
                score=50,
            )
        )
    return items


def fetch_showcase_projects(
    client: httpx.Client,
    *,
    list_url: str,
    detail_prefix: str,
    source_name: str,
    tool_hint: str,
    resolved_cache: dict[str, str],
    resolved_meta_cache: dict[str, dict[str, str]] | None = None,
    max_detail_fetches: int = 6,
    timeout: float = 20.0,
) -> tuple[list[DigestItem], dict[str, str], dict[str, dict[str, str]]]:
    """Fetch showcase listings and resolve unseen detail pages into live product URLs."""
    try:
        resp = client.get(list_url, headers=_HEADERS, timeout=timeout, follow_redirects=True)
        resp.raise_for_status()
    except httpx.HTTPError:
        return [], {}, {}

    soup = BeautifulSoup(resp.text, "html.parser")
    list_host = urlparse(list_url).netloc.lower().removeprefix("www.")
    meta_cache = resolved_meta_cache or {}

    entries: list[tuple[str, str]] = []
    seen_details: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if detail_prefix not in href:
            continue
        full_detail = urljoin(list_url, href).split("#", 1)[0].rstrip("/")
        parsed = urlparse(full_detail)
        if parsed.netloc.lower().removeprefix("www.") != list_host:
            continue
        if not parsed.path.startswith(detail_prefix):
            continue
        if full_detail in seen_details:
            continue
        seen_details.add(full_detail)
        card_title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        if not card_title:
            card_title = parsed.path.rsplit("/", 1)[-1].replace("-", " ").title()
        entries.append((full_detail, card_title))

    items: list[DigestItem] = []
    new_resolved: dict[str, str] = {}
    new_meta: dict[str, dict[str, str]] = {}
    fetches = 0

    for detail_url, card_title in entries:
        if detail_url in resolved_cache:
            ext_url = resolved_cache[detail_url]
            if ext_url and is_product_url(ext_url):
                cached_meta = meta_cache.get(detail_url, {})
                title = str(cached_meta.get("title") or card_title).strip()
                fallback_summary = (
                    f"Live web product built with {tool_hint}: {title} (via {source_name})."
                )
                summary = str(cached_meta.get("summary") or fallback_summary).strip()
                items.append(
                    DigestItem(
                        title=title,
                        url=ext_url,
                        source=source_name,
                        summary=summary,
                        score=60,
                        tool_hint=tool_hint,
                    )
                )
            continue

        if fetches >= max_detail_fetches:
            continue
        fetches += 1

        try:
            d_resp = client.get(detail_url, headers=_HEADERS, timeout=timeout, follow_redirects=True)
        except httpx.HTTPError:
            continue

        if d_resp.status_code in {404, 410}:
            new_resolved[detail_url] = ""
            continue
        if d_resp.status_code >= 400:
            continue

        d_soup = BeautifulSoup(d_resp.text, "html.parser")
        ext_url = _extract_detail_product_url(d_soup)
        if not ext_url or not is_product_url(ext_url):
            new_resolved[detail_url] = ""
            continue

        new_resolved[detail_url] = ext_url
        page_title = d_soup.title.get_text(" ", strip=True) if d_soup.title else ""
        clean_title = re.split(r"\s+[|\-–]\s+", page_title, maxsplit=1)[0].strip() or card_title
        desc = _extract_meta_description(d_soup)
        summary = desc or f"Live web product built with {tool_hint}: {clean_title} (via {source_name})."
        new_meta[detail_url] = {"title": clean_title, "summary": summary}
        items.append(
            DigestItem(
                title=clean_title,
                url=ext_url,
                source=source_name,
                summary=summary,
                score=60,
                tool_hint=tool_hint,
            )
        )

    return items, new_resolved, new_meta


def fetch_hn_items(
    client: httpx.Client,
    *,
    hours: int = 72,
    min_points: int = 10,
    timeout: float = 20.0,
) -> list[DigestItem]:
    """Fetch recent Show HN product launches (excluding GitHub/code-only links)."""
    since_ts = int((datetime.now(UTC) - timedelta(hours=hours)).timestamp())
    queries = [
        {
            "query": "lovable OR cursor OR bolt OR claude",
            "tags": "show_hn",
            "numericFilters": f"created_at_i>{since_ts},points>={min_points}",
            "hitsPerPage": 15,
        },
        {
            "tags": "show_hn",
            "numericFilters": f"created_at_i>{since_ts},points>={min_points}",
            "hitsPerPage": 20,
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
            url = str(hit.get("url") or "").strip()
            title = str(hit.get("title") or "").strip()
            if not title or not is_product_url(url):
                continue
            items.append(
                DigestItem(
                    title=title,
                    url=url,
                    source="Show HN",
                    published_at=str(hit.get("created_at") or ""),
                    summary=_clean_html_summary(str(hit.get("story_text") or "")),
                    score=points,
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
            if not title or not is_product_url(url):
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
        if not title or not is_product_url(url):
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
    resolved_cache: dict[str, str] | None = None,
    resolved_meta_cache: dict[str, dict[str, str]] | None = None,
    limit: int = 20,
    timeout: float = 20.0,
) -> tuple[list[DigestItem], dict[str, str], dict[str, dict[str, str]]]:
    """Collect, interleave, and deduplicate live Vibe-Coded product candidates."""
    seen_norm = {u.strip().rstrip("/") for u in (seen_urls or set()) if u.strip()}
    cache = dict(resolved_cache or {})
    meta_cache = dict(resolved_meta_cache or {})
    new_resolved: dict[str, str] = {}
    new_meta: dict[str, dict[str, str]] = {}

    lov_items, lov_res, lov_meta = fetch_showcase_projects(
        client,
        list_url=LOVABLE_LIST_URL,
        detail_prefix="/projects/",
        source_name="Made with Lovable",
        tool_hint="Lovable",
        resolved_cache=cache,
        resolved_meta_cache=meta_cache,
        timeout=timeout,
    )
    bolt_items, bolt_res, bolt_meta = fetch_showcase_projects(
        client,
        list_url=BOLT_LIST_URL,
        detail_prefix="/projects/",
        source_name="Made with Bolt",
        tool_hint="Bolt",
        resolved_cache=cache,
        resolved_meta_cache=meta_cache,
        timeout=timeout,
    )
    vibble_items, vib_res, vib_meta = fetch_showcase_projects(
        client,
        list_url=VIBBLE_LIST_URL,
        detail_prefix="/app/",
        source_name="VibbleLaunch",
        tool_hint="VibbleLaunch",
        resolved_cache=cache,
        resolved_meta_cache=meta_cache,
        timeout=timeout,
    )
    new_resolved.update(lov_res)
    new_resolved.update(bolt_res)
    new_resolved.update(vib_res)
    new_meta.update(lov_meta)
    new_meta.update(bolt_meta)
    new_meta.update(vib_meta)

    apps_items = fetch_vibecodedapps_items(client, timeout=timeout)

    def _unseen(items_list: list[DigestItem]) -> list[DigestItem]:
        return [
            it
            for it in items_list
            if it.url.strip().rstrip("/") and it.url.strip().rstrip("/") not in seen_norm
        ]

    tier1: list[DigestItem] = []
    for batch in itertools.zip_longest(
        _unseen(lov_items),
        _unseen(bolt_items),
        _unseen(vibble_items),
        _unseen(apps_items),
    ):
        for item in batch:
            if item is not None:
                tier1.append(item)

    hn_items = fetch_hn_items(client, timeout=timeout)
    hn_items.sort(key=lambda x: (x.score, x.published_at), reverse=True)
    rss_items = fetch_rss_items(client, rss_feeds, timeout=timeout) if rss_feeds else []

    unique: list[DigestItem] = []
    for item in [*tier1, *hn_items, *rss_items]:
        norm = item.url.strip().rstrip("/")
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        unique.append(item)
        if len(unique) >= limit:
            break

    return unique, new_resolved, new_meta


def fetch_product_page_context(
    client: httpx.Client,
    item: DigestItem,
    *,
    timeout: float = 12.0,
    max_bytes: int = 512_000,
) -> ProductPageContext:
    """Fetch and clean landing-page HTML context with SPA, anti-bot, and HTTP fallbacks."""
    has_summary = len(item.summary.strip()) >= 40
    fallback_or_dead = "fallback_only" if has_summary else "dead"
    fallback_or_transient = "fallback_only" if has_summary else "transient_error"

    raw_bytes = bytearray()
    try:
        with client.stream(
            "GET",
            item.url,
            headers=_HEADERS,
            timeout=timeout,
            follow_redirects=True,
        ) as resp:
            status = resp.status_code
            if status in {404, 410}:
                return ProductPageContext(status="dead")
            if status in {401, 403, 429}:
                return ProductPageContext(status=fallback_or_dead)
            if status >= 500 or status >= 400:
                return ProductPageContext(status=fallback_or_transient)

            content_type = resp.headers.get("content-type", "").lower()
            if content_type and ("text/html" not in content_type and "xhtml" not in content_type):
                return ProductPageContext(status="dead")

            encoding = resp.encoding or "utf-8"
            for chunk in resp.iter_bytes():
                remaining = max_bytes - len(raw_bytes)
                if remaining <= 0:
                    break
                raw_bytes.extend(chunk[:remaining])
    except (httpx.ConnectError, httpx.InvalidURL, httpx.UnsupportedProtocol):
        return ProductPageContext(status="dead")
    except httpx.TimeoutException:
        return ProductPageContext(status=fallback_or_transient)
    except httpx.HTTPError:
        return ProductPageContext(status=fallback_or_transient)

    html_text = bytes(raw_bytes).decode(encoding, errors="replace")
    soup = BeautifulSoup(html_text, "html.parser")
    page_title = re.sub(r"\s+", " ", soup.title.get_text(" ", strip=True)).strip() if soup.title else ""
    page_description = _extract_meta_description(soup)

    for tag in soup.find_all(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        tag.decompose()

    container = soup.find("main") or soup.find("article") or soup.body or soup
    raw_text = container.get_text(" ", strip=True) if container else ""
    page_excerpt = re.sub(r"\s+", " ", raw_text).strip()[:3500]

    if len(page_excerpt) < 80 and len(page_description) < 40:
        return ProductPageContext(
            status=fallback_or_dead,
            page_title=page_title[:200],
            page_description=page_description,
            page_excerpt=page_excerpt,
        )

    return ProductPageContext(
        status="ok",
        page_title=page_title[:200],
        page_description=page_description,
        page_excerpt=page_excerpt,
    )
