"""OpenRouter free LLM filtering and Russian-to-Vietnamese translation."""

from __future__ import annotations

import json
import re

import httpx
from pydantic import ValidationError

from .config import Settings
from .models import LLMResult, SourcePost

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
   - Do NOT leave ANY Russian/Cyrillic characters in `title_vi` or `body_vi`.
     Transliterate or use standard English/Vietnamese names.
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


class TransientLLMError(Exception):
    """Raised when OpenRouter fails transiently across all configured models."""


class ContentLLMError(Exception):
    """Raised when OpenRouter returns unusable/invalid content across all models."""


def is_obvious_ad(post: SourcePost) -> str | None:
    """Return a skip reason if the post matches deterministic Russian ad markers."""
    for pattern in _AD_PATTERNS:
        if pattern.search(post.text):
            return "RULE_AD_MARKER"
    return None


def has_cyrillic(text: str) -> bool:
    """Return True if any Cyrillic character remains in text."""
    return bool(_CYRILLIC_RE.search(text))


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
    """Extract a short, safe error message from an OpenRouter error response."""
    try:
        err = response.json().get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
        elif isinstance(err, str):
            msg = err.strip()
        else:
            msg = ""
    except ValueError:
        msg = ""
    return f":{msg[:160]}" if msg else ""


_CONDENSE_PROMPT = """You are editing a Vietnamese AI/ML Telegram post
so it fits inside a single photo caption.
Shorten `title_vi` and `body_vi` so their combined plain text is AT MOST {max_chars} characters.
Keep all core facts, key metrics/numbers, Markdown **bold** emphasis, and external URLs.
Do NOT leave any Cyrillic characters. Keep `keep: true` and preserve `category`.
Return ONLY valid JSON matching:
{{"keep": true, "reason": "...", "category": "#Tag", "title_vi": "...", "body_vi": "..."}}"""


class OpenRouterClient:
    """Calls OpenRouter chat completions with sequential :free model fallback."""

    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        self.settings = settings
        self.client = client
        self._models = list(settings.openrouter_models)
        self._dead_models: set[str] = set()

    def _run_with_fallback(self, system_prompt: str, user_payload: str) -> tuple[LLMResult, str]:
        """Execute a JSON-schema prompt across fallback models with 1-shot repair."""
        headers = {
            "Authorization": f"Bearer {self.settings.openrouter_api_key}",
            "Content-Type": "application/json",
            "X-Title": "MLNews",
        }

        transient_failures: list[str] = []
        content_failures: list[str] = []

        for model in list(self._models):
            if model in self._dead_models:
                continue
            if "gemma" in model.lower() or model == "openrouter/free":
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
                        OPENROUTER_URL,
                        headers=headers,
                        json={
                            "model": model,
                            "messages": messages,
                            "temperature": 0.1,
                            "max_tokens": 8192,
                        },
                        timeout=self.settings.request_timeout,
                    )
                except httpx.TransportError as exc:
                    model_failed_transient = True
                    model_failure_tag = f"{model}:transport:{type(exc).__name__}"
                    break

                if response.status_code in {401, 403}:
                    raise RuntimeError(
                        f"OpenRouter authentication error ({response.status_code})"
                        f"{_extract_error_detail(response)}."
                    )
                if response.status_code in {404, 429} or response.status_code >= 500:
                    if response.status_code == 404:
                        self._dead_models.add(model)
                    model_failed_transient = True
                    model_failure_tag = (
                        f"{model}:http_{response.status_code}{_extract_error_detail(response)}"
                    )
                    break
                if response.status_code >= 400:
                    model_failure_tag = (
                        f"{model}:http_{response.status_code}{_extract_error_detail(response)}"
                    )
                    break

                try:
                    body_json = response.json()
                except ValueError:
                    model_failure_tag = f"{model}:invalid_json"
                    break

                if isinstance(body_json, dict) and "error" in body_json and "choices" not in body_json:
                    err = body_json.get("error")
                    code = err.get("code") if isinstance(err, dict) else None
                    if code in {404, 429} or (isinstance(code, int) and code >= 500):
                        model_failed_transient = True
                    model_failure_tag = f"{model}:api_error{_extract_error_detail(response)}"
                    break

                try:
                    raw_content = body_json["choices"][0]["message"]["content"]
                    if not isinstance(raw_content, str):
                        raise TypeError("non-string content")
                    result = _parse_llm_result(raw_content)
                except (KeyError, IndexError, TypeError, ValueError, ValidationError):
                    model_failure_tag = f"{model}:invalid_json"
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
                        model_failure_tag = f"{model}:empty_translation"
                        break
                    combined = result.title_vi + "\n" + result.body_vi
                    if has_cyrillic(combined):
                        bad_words = sorted(set(_CYRILLIC_RE.findall(combined)))[:8]
                        full_bad = sorted(
                            {w for w in combined.split() if _CYRILLIC_RE.search(w)}
                        )[:8]
                        hint = ", ".join(full_bad or bad_words)
                        model_failure_tag = f"{model}:cyrillic_leftover"
                        if attempt == 0:
                            messages.append({"role": "assistant", "content": raw_content})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"Your JSON still contains Cyrillic words ({hint}). "
                                        "Translate or transliterate them completely into "
                                        "Vietnamese/English and return ONLY valid JSON."
                                    ),
                                }
                            )
                            continue
                        break

                if model in self._models:
                    self._models.remove(model)
                    self._models.insert(0, model)
                return result, model

            if model_failed_transient:
                transient_failures.append(model_failure_tag)
            elif model_failure_tag:
                content_failures.append(model_failure_tag)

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
