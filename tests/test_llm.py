import json

import httpx
import pytest

from mlnews.config import DEFAULT_OPENROUTER_MODELS, Settings
from mlnews.llm import ContentLLMError, OpenRouterClient, TransientLLMError, has_cyrillic, is_obvious_ad
from mlnews.models import LLMResult, SourcePost


def _post(text="OpenAI выпустила новую модель https://openai.com"):
    return SourcePost(
        post_id=1,
        url="https://t.me/ch/1",
        published_at="2026-12-10T08:00:00+00:00",
        text=text,
        photo_urls=[],
    )


def test_obvious_ad_and_cyrillic_helpers():
    assert is_obvious_ad(_post("Курс по Python #реклама erid=2Vtzq")) is not None
    assert is_obvious_ad(_post("OpenAI выпустила модель")) is None
    assert has_cyrillic("Bản dịch sót chữ Привет") is True
    assert has_cyrillic("OpenAI ra mắt mô hình LLM mới") is False


def test_openrouter_fallback_on_429_and_code_fenced_json():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["model"])
        if body["model"] == "m1:free":
            return httpx.Response(429, json={"error": "rate_limited"})
        payload = (
            '```json\n'
            '{"keep": true, "reason": "Global AI news", "category": "#LLM", '
            '"title_vi": "OpenAI ra mắt model mới", "body_vi": "Chi tiết tại https://openai.com"}\n'
            '```'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = OpenRouterClient(settings, client).filter_and_translate(_post())

    assert calls == ["m1:free", "m2:free"]
    assert used == "m2:free"
    assert res.keep is True
    assert res.title_vi == "OpenAI ra mắt model mới"


def test_openrouter_rejects_cyrillic_leftover_and_raises_content_error():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = (
            '{"keep": true, "reason": "ok", "category": "#AI", '
            '"title_vi": "Tin mới", "body_vi": "Sót tiếng Nga Привет"}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ContentLLMError):
            OpenRouterClient(settings, client).filter_and_translate(_post())


def test_openrouter_all_429_raises_transient_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate_limited"})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TransientLLMError):
            OpenRouterClient(settings, client).filter_and_translate(_post())


def test_openrouter_gemma_folds_system_prompt_and_uses_4096_max_tokens():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        payload = '{"keep": false, "reason": "Quảng cáo", "category": "", "title_vi": "", "body_vi": ""}'
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["google/gemma-3-27b-it:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, _ = OpenRouterClient(settings, client).filter_and_translate(_post())

    assert res.keep is False
    assert "openrouter/free" in DEFAULT_OPENROUTER_MODELS
    assert captured["body"]["max_tokens"] == 8192
    roles = [m["role"] for m in captured["body"]["messages"]]
    assert "system" not in roles
    assert len(roles) == 1 and roles[0] == "user"


def test_openrouter_error_includes_api_error_message_and_uses_live_default_models():
    assert "google/gemma-4-31b-it:free" in DEFAULT_OPENROUTER_MODELS
    assert "openrouter/free" in DEFAULT_OPENROUTER_MODELS

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"error": {"message": "No endpoints found matching your data policy"}},
        )

    settings = Settings(openrouter_api_key="k", openrouter_models=["openrouter/free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TransientLLMError, match="No endpoints found matching your data policy"):
            OpenRouterClient(settings, client).filter_and_translate(_post())


def test_openrouter_promotes_working_model_and_skips_404_on_next_post():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        calls.append(model)
        if model == "m1:free":
            return httpx.Response(404, json={"error": {"message": "Not found"}})
        payload = '{"keep": false, "reason": "skip", "category": "", "title_vi": "", "body_vi": ""}'
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        llm = OpenRouterClient(settings, client)
        llm.filter_and_translate(_post())
        llm.filter_and_translate(_post())

    assert calls == ["m1:free", "m2:free", "m2:free"]


def test_openrouter_parses_json_with_literal_newlines_and_trailing_text():
    raw = (
        '{"keep": true, "reason": "ok", "category": "#AI", '
        '"title_vi": "Anthropic phân tích tốc độ AI", '
        '"body_vi": "Đoạn 1\n\nĐoạn 2"}\n\nHy vọng hữu ích!'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": raw}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = OpenRouterClient(settings, client).filter_and_translate(_post())

    assert used == "m1:free"
    assert res.keep is True
    assert "Đoạn 1\n\nĐoạn 2" == res.body_vi


def test_openrouter_repairs_cyrillic_leftover_on_same_model():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        attempts.append(body["messages"])
        if len(attempts) == 1:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#AI", '
                '"title_vi": "Anthropic AI", "body_vi": "Дисклеймер: thử nghiệm"}'
            )
        else:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#AI", '
                '"title_vi": "Anthropic AI", "body_vi": "Lưu ý: thử nghiệm"}'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free", "m2:free"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = OpenRouterClient(settings, client).filter_and_translate(_post())

    assert used == "m1:free"
    assert len(attempts) == 2
    assert "Дисклеймер" in attempts[1][-1]["content"]
    assert res.body_vi == "Lưu ý: thử nghiệm"


def test_openrouter_condense_for_caption_shortens_long_translation():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = (
            '{"keep": true, "reason": "ok", "category": "#AI", '
            '"title_vi": "Tiêu đề gọn", "body_vi": "Nội dung đã nén gọn."}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(openrouter_api_key="k", openrouter_models=["m1:free"])
    long_res = LLMResult(
        keep=True,
        reason="ok",
        category="#AI",
        title_vi="Tiêu đề rất dài",
        body_vi="Nội dung rất dài. " * 100,
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        condensed, model = OpenRouterClient(settings, client).condense_for_caption(
            long_res, _post(), max_chars=850
        )

    assert model == "m1:free"
    assert condensed.body_vi == "Nội dung đã nén gọn."


def test_has_non_latin_catches_cjk_cyrillic_hangul_and_allows_vietnamese_and_math():
    from mlnews.llm import has_non_latin

    assert has_non_latin("🤖 Tiếng Việt có dấu ă â đ ê ô ơ ư và α, λ ≤ 100%") is False
    assert has_non_latin("Bản dịch lẫn chữ 模型 của Trung Quốc") is True
    assert has_non_latin("Bản dịch lẫn chữ Привет") is True
    assert has_non_latin("Bản dịch lẫn chữ 모델") is True


def test_hub_routes_gemini_then_nvidia_then_openrouter_on_429():
    from mlnews.llm import LLMHub

    visited = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        model = json.loads(request.content)["model"]
        visited.append((request.url.host, model))
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(429, json={"error": {"message": "quota exceeded"}})
        payload = (
            '{"keep": true, "reason": "ok", "category": "#AI", '
            '"title_vi": "Tin từ NVIDIA", "body_vi": "Nội dung chuẩn tiếng Việt."}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(
        gemini_api_key="g-key",
        gemini_models=["gemini-4-hydrogen"],
        nvidia_api_key="n-key",
        nvidia_models=["nvidia/nemotron-3-ultra-550b-a55b"],
        openrouter_api_key="o-key",
        openrouter_models=["openrouter/free"],
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = LLMHub(settings, client).filter_and_translate(_post())

    assert visited == [
        ("generativelanguage.googleapis.com", "gemini-4-hydrogen"),
        ("integrate.api.nvidia.com", "nvidia/nemotron-3-ultra-550b-a55b"),
    ]
    assert used == "nvidia:nvidia/nemotron-3-ultra-550b-a55b"
    assert res.title_vi == "Tin từ NVIDIA"


def test_hub_repairs_cjk_characters_on_same_model():
    from mlnews.llm import LLMHub

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#LLM", '
                '"title_vi": "Mô hình mới", "body_vi": "Đây là 模型 AI mới."}'
            )
        else:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#LLM", '
                '"title_vi": "Mô hình mới", "body_vi": "Đây là mô hình AI mới."}'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(gemini_api_key="g-key", gemini_models=["gemini-4-hydrogen"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = LLMHub(settings, client).filter_and_translate(_post())

    assert calls == 2
    assert used == "gemini:gemini-4-hydrogen"
    assert res.body_vi == "Đây là mô hình AI mới."


def test_hub_repairs_unaccented_vietnamese_translation():
    from mlnews.llm import LLMHub, has_vietnamese_diacritics

    assert has_vietnamese_diacritics("Bai viet phu hop") is False
    assert has_vietnamese_diacritics("Bài viết phù hợp") is True

    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(json.loads(request.content)["messages"])
        if len(attempts) == 1:
            payload = (
                '{"keep": true, "reason": "Bai viet phu hop", "category": "#AI", '
                '"title_vi": "Anthropic du bao toc do AI", '
                '"body_vi": "Nghien cuu moi cua Anthropic ve toc do phat trien AI."}'
            )
        else:
            payload = (
                '{"keep": true, "reason": "Bài viết phù hợp", "category": "#AI", '
                '"title_vi": "Anthropic dự báo tốc độ AI", '
                '"body_vi": "Nghiên cứu mới của Anthropic về tốc độ phát triển AI."}'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(gemini_api_key="g-key", gemini_models=["gemini-3.8-flash"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, used = LLMHub(settings, client).filter_and_translate(_post())

    assert len(attempts) == 2
    assert "diacritics" in attempts[1][-1]["content"].lower()
    assert res.title_vi == "Anthropic dự báo tốc độ AI"
    assert used == "gemini:gemini-3.8-flash"


def test_hub_catches_unaccented_title_even_when_body_has_diacritics():
    from mlnews.llm import LLMHub

    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(json.loads(request.content)["messages"])
        if len(attempts) == 1:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#VibeCoding", '
                '"title_vi": "Tong hop y tuong AI & Vibe Coding hom nay", '
                '"body_vi": "1. **VibeDB** — Công cụ tạo schema bằng prompt tiếng Việt có dấu."}'
            )
        else:
            payload = (
                '{"keep": true, "reason": "ok", "category": "#VibeCoding", '
                '"title_vi": "Tổng hợp ý tưởng AI & Vibe Coding hôm nay", '
                '"body_vi": "1. **VibeDB** — Công cụ tạo schema bằng prompt tiếng Việt có dấu."}'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(gemini_api_key="g-key", gemini_models=["gemini-3.5-flash-lite"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res, _ = LLMHub(settings, client).filter_and_translate(_post())

    assert len(attempts) == 2
    assert res.title_vi == "Tổng hợp ý tưởng AI & Vibe Coding hôm nay"


def test_hub_catches_partially_unaccented_body_paragraph():
    from mlnews.llm import LLMHub, has_full_vietnamese_diacritics

    assert (
        has_full_vietnamese_diacritics(
            "Tiêu đề chuẩn",
            "1. **VibeDB** — Công cụ rất hay.\n"
            "2. **AgentKit** — Ung dung ho tro lap trinh AI tu dong cho developer moi ngay.",
        )
        is False
    )
    assert (
        has_full_vietnamese_diacritics(
            "Tiêu đề chuẩn",
            "1. **VibeDB** — Công cụ tạo schema tại https://vibedb.example/very-long-english-path-here",
        )
        is True
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = (
            '{"keep": true, "reason": "ok", "category": "#AI", '
            '"title_vi": "Tiêu đề có dấu", '
            '"body_vi": "1. **A** — Mô tả có dấu.\n'
            '2. **B** — Day la mot doan van tieng Viet khong dau rat dai bi sot."}'
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    settings = Settings(gemini_api_key="g-key", gemini_models=["m1"])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ContentLLMError, match="missing_vietnamese_diacritics"):
            LLMHub(settings, client).filter_and_translate(_post())
