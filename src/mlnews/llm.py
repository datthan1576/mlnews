"""Multi-provider free LLM hub (Google AI Studio, NVIDIA NIM, OpenRouter)."""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from .config import Settings
from .models import DigestItem, LLMResult, ProductPageContext, SourcePost

GEMINI_CHAT_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_AD_PATTERNS = (
    re.compile(r"#реклама\b", re.IGNORECASE),
    re.compile(r"\berid\s*[:=]\s*[A-Za-z0-9_-]+", re.IGNORECASE),
    re.compile(r"\bреклама\.\s*ооо\b", re.IGNORECASE),
)

_SYSTEM_PROMPT = """You are an AI/ML news editor curating posts from a Russian Telegram channel
for a Vietnamese AI/ML engineering audience.

Given a source post (text + URLs), do two things in a single JSON response:
1. FILTER (decide `keep`):
   - Set `keep: false` if the post is:
     * Advertising, paid course promo, affiliate promo, or channel cross-promotion.
     * Russia-local only: job postings in Russia, offline events/conferences in Russia,
       or domestic Russian services/regulations/apps only relevant to residents of Russia
       (e.g. local Sber/Yandex/VK/T-Bank consumer promos or Russian legal notices).
   - Set `keep: true` if the post is about global AI/ML/Data science news, research papers,
     new models, open-source tools/repos, benchmarks, engineering techniques, or global
     tech companies — even though the source text is written in Russian.
2. TRANSLATE & LOCALIZE (when `keep: true`):
   - Translate `title_vi` (concise, informative Vietnamese headline) and `body_vi`
     (natural, clear technical Vietnamese for Vietnamese engineers).
   - Write strictly in proper Vietnamese WITH FULL DIACRITICS (tiếng Việt có dấu đầy đủ,
     e.g. "mô hình", "nghiên cứu"). NEVER output unaccented Vietnamese (không dấu).
   - Keep standard English AI/ML terms untranslated where natural (LLM, RAG, Agent,
     Fine-tuning, Inference, Benchmark, SOTA, Open-source, API, GPU, Token, Transformer...).
   - Preserve emphasis from the source post using Markdown **bold** and `code`
     where appropriate (e.g. **Company**: ...), and use plain URLs (never raw HTML tags).
   - Preserve ALL numbers, model names, company names, and external reference URLs
     (GitHub, arXiv, HuggingFace, official blogs) accurately.
   - Remove any footer, @handle, or Telegram link referring to the source channel
     itself (such as @ai_machinelearning_big_data or t.me/ai_machinelearning_big_data).
   - LENGTH RULE: When `has_photos` is true, keep `title_vi` + `body_vi` concise
     (target 500-820 characters total, max ~850 characters) so the entire post
     fits inside a single Telegram photo caption (1024-char limit). Keep key
     facts, metrics, Markdown **bold** emphasis, and external reference URLs;
     trim filler prose. When `has_photos` is false, translate full details cleanly.
   - Do NOT leave ANY non-Latin characters (Russian/Cyrillic, Chinese/CJK, Japanese,
     Korean, etc.) in `title_vi` or `body_vi`. Transliterate or use standard
     English/Vietnamese names.
   - Choose one short hashtag for `category` from:
     `#AI`, `#LLM`, `#Paper`, `#OpenSource`, `#Tools`, `#Data`, `#MLOps`.

Return ONLY valid JSON matching this exact schema (no extra commentary):
{
  "keep": boolean,
  "reason": "short explanation in Vietnamese",
  "category": "#Tag",
  "title_vi": "Vietnamese title or empty string if keep=false",
  "body_vi": "Vietnamese body or empty string if keep=false"
}"""

_DIGEST_PROMPT = """You are a Vietnamese AI product analyst spotlighting ONE live, real-world product
built with AI or Vibe Coding (SaaS, web app, mobile app, or end-user tool) per post.

Given JSON for a single candidate product (including `title`, `url`, `source`, `summary`,
`tool_hint`, and optional `page_title`, `page_description`, `page_excerpt` fetched from its site):
1. First verify whether this is a REAL, LIVE PRODUCT for end-users or businesses:
   - Return `keep: false` immediately if it is primarily an open-source code repository/script,
     developer library/template/boilerplate, CLI-only coding tool, blog post, news article,
     or an empty/spam page with no clear product value.
   - Return `keep: true` if it is a concrete, live software product / app / SaaS idea.
2. When `keep: true`, write ONE detailed Vietnamese spotlight (`title_vi` + `body_vi`) under 3200 chars:
   - `title_vi`: Product name + concise core value proposition in Vietnamese (no leading emoji).
   - `body_vi`: Structure clearly with Markdown bold section headers using facts from the input
     (do NOT invent features, pricing, or metrics not grounded in the input):
     * **Bài toán & Đối tượng:** What pain point it solves and who uses it.
     * **Tính năng & Cách hoạt động:** Key workflows/features from the landing page or showcase.
     * **Góc độ Vibe Coding & Mô hình giá trị:** Builder/tool used (`tool_hint` if provided) or MVP
       feasibility + how it creates/captures value.
     * **Gợi ý cho builder Việt Nam:** How Vietnamese makers can learn from, localize, or adapt
       this niche product idea.
     * Link at the end: `[Trải nghiệm tại đây](url)` preserving the exact input `url`.
   - Write strictly in proper Vietnamese WITH FULL DIACRITICS (tiếng Việt có dấu đầy đủ).
     NEVER output unaccented Vietnamese (không dấu).
   - Keep standard English product/AI terms (SaaS, MVP, AI Agent, Vibe Coding, Lovable, Bolt, Cursor).
   - Do NOT leave any disallowed non-Latin characters (Cyrillic, CJK, Hangul).
   - Set `category` to `#VibeCoding`.

Return ONLY valid JSON matching:
{"keep": true, "reason": "short Vietnamese summary", "category": "#VibeCoding",
  "title_vi": "...", "body_vi": "..."}"""

_CONDENSE_PROMPT = """You are editing a Vietnamese AI/ML Telegram post
so it fits inside a single photo caption.
Shorten `title_vi` and `body_vi` so their combined plain text is AT MOST {max_chars} characters.
Keep all core facts, key metrics/numbers, Markdown **bold** emphasis, and external URLs.
Write strictly in proper Vietnamese WITH FULL DIACRITICS (tiếng Việt có dấu đầy đủ).
NEVER output unaccented Vietnamese (không dấu).
Do NOT leave any non-Latin characters (Cyrillic, CJK, Japanese, Korean).
Keep `keep: true` and preserve `category`.
Return ONLY valid JSON matching:
{{"keep": true, "reason": "...", "category": "#Tag", "title_vi": "...", "body_vi": "..."}}"""


class TransientLLMError(Exception):
    """Raised when configured LLM providers fail transiently across all models."""


class ContentLLMError(Exception):
    """Raised when configured LLM providers return unusable/invalid content across all models."""


def is_obvious_ad(post: SourcePost) -> str | None:
    """Return a skip reason if the post matches deterministic Russian ad markers."""
    for pattern in _AD_PATTERNS:
        if pattern.search(post.text):
            return "RULE_AD_MARKER"
    return None


def _is_disallowed_letter(ch: str) -> bool:
    if not unicodedata.category(ch).startswith("L"):
        return False
    name = unicodedata.name(ch, "")
    return "LATIN" not in name and "GREEK" not in name


def has_cyrillic(text: str) -> bool:
    """Return True if any Cyrillic character remains in text."""
    return bool(_CYRILLIC_RE.search(text))


def find_non_latin_words(text: str) -> list[str]:
    """Return unique tokens containing disallowed non-Latin letters (Cyrillic, CJK, Hangul, etc.)."""
    bad: list[str] = []
    seen: set[str] = set()
    for word in text.split():
        if any(_is_disallowed_letter(ch) for ch in word) and word not in seen:
            seen.add(word)
            bad.append(word)
    return bad


_VIET_DIACRITICS_RE = re.compile(
    r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)


def has_vietnamese_diacritics(text: str) -> bool:
    """Return True if text contains at least one Vietnamese accented letter."""
    return bool(_VIET_DIACRITICS_RE.search(text))


def _strip_urls_and_code(text: str) -> str:
    cleaned = re.sub(r"\[([^\]\n]+)\]\((?:https?://[^\s)]+)\)", r"\1", text)
    cleaned = re.sub(r"`[^`\n]+`", " ", cleaned)
    return re.sub(r"https?://\S+", " ", cleaned)


def has_full_vietnamese_diacritics(title_vi: str, body_vi: str) -> bool:
    """Verify title and substantive body lines are accented Vietnamese rather than unaccented."""
    title_clean = _strip_urls_and_code(title_vi)
    if sum(c.isalpha() for c in title_clean) >= 15 and not has_vietnamese_diacritics(title_clean):
        return False

    body_clean = _strip_urls_and_code(body_vi)
    for line in body_clean.splitlines():
        if sum(c.isalpha() for c in line) >= 35 and not has_vietnamese_diacritics(line):
            return False

    combined_clean = f"{title_clean}\n{body_clean}"
    alpha_count = sum(c.isalpha() for c in combined_clean)
    if alpha_count >= 100:
        accent_count = len(_VIET_DIACRITICS_RE.findall(combined_clean))
        if accent_count / alpha_count < 0.03:
            return False
    return True


def has_non_latin(text: str) -> bool:
    """Return True if text contains any disallowed non-Latin letter."""
    return any(_is_disallowed_letter(ch) for ch in text)


def _strip_json_payload(raw: str) -> str:
    """Strip reasoning tags and markdown code fences around a JSON object."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>", 1)[1].strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    return cleaned


def _parse_llm_result(raw: str) -> LLMResult:
    """Parse LLM JSON tolerating code fences, trailing text, and literal newlines."""
    cleaned = _strip_json_payload(raw)
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("No JSON object found")
    obj, _ = json.JSONDecoder(strict=False).raw_decode(cleaned, start)
    return LLMResult.model_validate(obj)


def _extract_error_detail(response: httpx.Response) -> str:
    """Extract a short, safe error message from an OpenAI-compatible error response."""
    try:
        payload = response.json()
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
        elif isinstance(err, str):
            msg = err.strip()
        else:
            msg = ""
    except ValueError:
        msg = ""
    return f":{msg[:160]}" if msg else ""


@dataclass(frozen=True, slots=True)
class _ModelTarget:
    provider: str
    url: str
    api_key: str
    model: str

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"


class LLMHub:
    """Routes requests across configured free providers (Gemini, NVIDIA NIM, OpenRouter)."""

    def __init__(
        self,
        settings: Settings,
        client: httpx.Client,
        *,
        include_provider_prefix: bool = True,
    ) -> None:
        self.settings = settings
        self.client = client
        self.include_provider_prefix = include_provider_prefix
        self._targets: list[_ModelTarget] = []
        if settings.gemini_api_key:
            for model in settings.gemini_models:
                self._targets.append(
                    _ModelTarget("gemini", GEMINI_CHAT_URL, settings.gemini_api_key, model)
                )
        if settings.nvidia_api_key:
            for model in settings.nvidia_models:
                self._targets.append(
                    _ModelTarget("nvidia", NVIDIA_CHAT_URL, settings.nvidia_api_key, model)
                )
        if settings.openrouter_api_key:
            for model in settings.openrouter_models:
                self._targets.append(
                    _ModelTarget("openrouter", OPENROUTER_URL, settings.openrouter_api_key, model)
                )
        self._dead_targets: set[_ModelTarget] = set()

    def _run_with_fallback(self, system_prompt: str, user_payload: str) -> tuple[LLMResult, str]:
        """Execute a JSON-schema prompt across provider/model targets with 1-shot repair."""
        transient_failures: list[str] = []
        content_failures: list[str] = []

        for target in list(self._targets):
            if target in self._dead_targets:
                continue

            headers = {
                "Authorization": f"Bearer {target.api_key}",
                "Content-Type": "application/json",
            }
            if target.provider == "openrouter":
                headers["X-Title"] = "MLNews"

            if "gemma" in target.model.lower() or target.model == "openrouter/free":
                messages = [
                    {"role": "user", "content": f"{system_prompt}\n\nInput JSON:\n{user_payload}"}
                ]
            else:
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_payload},
                ]

            model_failed_transient = False
            model_failure_tag = ""

            for attempt in range(2):
                try:
                    response = self.client.post(
                        target.url,
                        headers=headers,
                        json={
                            "model": target.model,
                            "messages": messages,
                            "temperature": 0.1,
                            "max_tokens": 8192,
                        },
                        timeout=self.settings.request_timeout,
                    )
                except httpx.TransportError as exc:
                    model_failed_transient = True
                    model_failure_tag = f"{target.label}:transport:{type(exc).__name__}"
                    break

                if response.status_code in {401, 403}:
                    raise RuntimeError(
                        f"{target.provider} authentication error ({response.status_code})"
                        f"{_extract_error_detail(response)}."
                    )
                if response.status_code in {404, 429} or response.status_code >= 500:
                    if response.status_code == 404:
                        self._dead_targets.add(target)
                    model_failed_transient = True
                    model_failure_tag = (
                        f"{target.label}:http_{response.status_code}"
                        f"{_extract_error_detail(response)}"
                    )
                    break
                if response.status_code >= 400:
                    model_failure_tag = (
                        f"{target.label}:http_{response.status_code}"
                        f"{_extract_error_detail(response)}"
                    )
                    break

                try:
                    body_json = response.json()
                except ValueError:
                    model_failure_tag = f"{target.label}:invalid_json"
                    break

                if isinstance(body_json, dict) and "error" in body_json and "choices" not in body_json:
                    err = body_json.get("error")
                    code = err.get("code") if isinstance(err, dict) else None
                    if code in {404, 429} or (isinstance(code, int) and code >= 500):
                        model_failed_transient = True
                    model_failure_tag = f"{target.label}:api_error{_extract_error_detail(response)}"
                    break

                try:
                    raw_content = body_json["choices"][0]["message"]["content"]
                    if not isinstance(raw_content, str):
                        raise TypeError("non-string content")
                    result = _parse_llm_result(raw_content)
                except (KeyError, IndexError, TypeError, ValueError, ValidationError):
                    model_failure_tag = f"{target.label}:invalid_json"
                    if attempt == 0:
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "Your previous output was not valid JSON matching the schema. "
                                    "Return ONLY a single complete JSON object."
                                ),
                            }
                        )
                        continue
                    break

                if result.keep:
                    if not result.title_vi.strip() or not result.body_vi.strip():
                        model_failure_tag = f"{target.label}:empty_translation"
                        break
                    combined = result.title_vi + "\n" + result.body_vi
                    if has_non_latin(combined):
                        bad_words = find_non_latin_words(combined)[:8]
                        hint = ", ".join(bad_words) or "non-Latin script"
                        model_failure_tag = f"{target.label}:non_latin_leftover"
                        if attempt == 0:
                            messages.append({"role": "assistant", "content": raw_content})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"Your JSON still contains non-Latin words ({hint}). "
                                        "Translate or transliterate them completely into "
                                        "Vietnamese/English (Latin script only) and return ONLY "
                                        "valid JSON."
                                    ),
                                }
                            )
                            continue
                        break
                    if len(combined.strip()) >= 20 and not has_full_vietnamese_diacritics(
                        result.title_vi, result.body_vi
                    ):
                        model_failure_tag = f"{target.label}:missing_vietnamese_diacritics"
                        if attempt == 0:
                            messages.append({"role": "assistant", "content": raw_content})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Your Vietnamese translation is missing Vietnamese "
                                        "diacritics (tiếng Việt không dấu). Rewrite title_vi and "
                                        "body_vi in proper Vietnamese WITH FULL DIACRITICS "
                                        "(có dấu đầy đủ) and return ONLY valid JSON."
                                    ),
                                }
                            )
                            continue
                        break

                if target in self._targets:
                    self._targets.remove(target)
                    self._targets.insert(0, target)
                used = target.label if self.include_provider_prefix else target.model
                return result, used

            if model_failed_transient:
                transient_failures.append(model_failure_tag)
            elif model_failure_tag:
                content_failures.append(model_failure_tag)
            if model_failure_tag:
                print(f"[llm] skip {model_failure_tag}", file=sys.stderr, flush=True)

        if content_failures:
            raise ContentLLMError("; ".join(content_failures + transient_failures))
        raise TransientLLMError("; ".join(transient_failures) or "NO_MODELS_CONFIGURED")

    def filter_and_translate(self, post: SourcePost) -> tuple[LLMResult, str]:
        """Filter and translate a single SourcePost, returning (LLMResult, model_used)."""
        user_payload = json.dumps(
            {
                "post_id": post.post_id,
                "published_at": post.published_at,
                "text": post.text,
                "has_photos": bool(post.photo_urls),
                "has_unsupported_media": post.has_unsupported_media,
            },
            ensure_ascii=False,
        )
        return self._run_with_fallback(_SYSTEM_PROMPT, user_payload)

    def condense_for_caption(
        self, result: LLMResult, post: SourcePost, max_chars: int = 850
    ) -> tuple[LLMResult, str]:
        """Condense an already-translated photo post so it fits inside a 1024-char caption."""
        user_payload = json.dumps(
            {
                "post_id": post.post_id,
                "category": result.category,
                "reason": result.reason,
                "title_vi": result.title_vi,
                "body_vi": result.body_vi,
            },
            ensure_ascii=False,
        )
        return self._run_with_fallback(_CONDENSE_PROMPT.format(max_chars=max_chars), user_payload)

    def summarize_digest(
        self,
        item: DigestItem,
        page: ProductPageContext | None = None,
    ) -> tuple[LLMResult, str]:
        """Evaluate and write a deep-dive Vietnamese spotlight for one live product."""
        payload = item.model_dump()
        if page is not None:
            payload.update(
                {
                    "page_status": page.status,
                    "page_title": page.page_title,
                    "page_description": page.page_description,
                    "page_excerpt": page.page_excerpt,
                }
            )
        user_payload = json.dumps(payload, ensure_ascii=False)
        return self._run_with_fallback(_DIGEST_PROMPT, user_payload)


class OpenRouterClient(LLMHub):
    """Backwards-compatible OpenRouter-only client wrapper."""

    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        or_only = Settings(
            openrouter_api_key=settings.openrouter_api_key,
            openrouter_models=list(settings.openrouter_models),
            request_timeout=settings.request_timeout,
        )
        super().__init__(or_only, client, include_provider_prefix=False)
