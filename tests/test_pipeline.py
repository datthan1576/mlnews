from pathlib import Path

import pytest

from mlnews.__main__ import main
from mlnews.config import Settings
from mlnews.llm import ContentLLMError, TransientLLMError
from mlnews.models import LLMResult, SourcePost
from mlnews.pipeline import run_pipeline
from mlnews.state import StateStore


def _posts(*ids):
    return [
        SourcePost(
            post_id=i,
            url=f"https://t.me/ch/{i}",
            published_at="2026-12-10T08:00:00+00:00",
            text=f"Post {i}",
            photo_urls=[],
        )
        for i in ids
    ]


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def filter_and_translate(self, post):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, "m1:free"


class FakePublisher:
    def __init__(self):
        self.sent = []

    def publish(self, result, post):
        self.sent.append(post.post_id)


def test_first_run_anchors_without_publishing(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    llm = FakeLLM([])
    pub = FakePublisher()
    summary = run_pipeline(
        Settings(), fetch_fn=lambda last: _posts(10, 11, 12), llm=llm, publisher=pub, store=store
    )
    assert summary["anchored_at"] == 12
    assert store.load().last_post_id == 12
    assert llm.calls == 0 and pub.sent == []


def test_zero_new_posts_makes_no_llm_calls_and_no_state_write(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 50
    store.save(s)
    mtime_before = (tmp_path / "state.json").stat().st_mtime_ns

    llm = FakeLLM([])
    pub = FakePublisher()
    summary = run_pipeline(Settings(), fetch_fn=lambda last: [], llm=llm, publisher=pub, store=store)
    assert summary["fetched"] == 0
    assert llm.calls == 0
    assert (tmp_path / "state.json").stat().st_mtime_ns == mtime_before


def test_transient_error_halts_and_poison_pill_skips_after_3_runs(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    settings = Settings(max_retries_per_post=3)
    posts = _posts(11, 12)
    pub = FakePublisher()

    for expected_retry in (1, 2):
        run_pipeline(
            settings,
            fetch_fn=lambda last: posts,
            llm=FakeLLM([TransientLLMError("429")]),
            publisher=pub,
            store=store,
        )
        st = store.load()
        assert st.last_post_id == 10
        assert st.retry_counts["11"] == expected_retry

    llm3 = FakeLLM(
        [
            ContentLLMError("bad json"),
            LLMResult(keep=True, reason="ok", category="#AI", title_vi="T12", body_vi="B12"),
        ]
    )
    run_pipeline(settings, fetch_fn=lambda last: posts, llm=llm3, publisher=pub, store=store)
    st = store.load()
    assert st.last_post_id == 12
    assert pub.sent == [12]
    assert any(r.post_id == 11 and r.status == "failed_skipped" for r in st.recent_posts)


def test_dry_run_never_publishes_or_writes_state(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    llm = FakeLLM([LLMResult(keep=True, reason="ok", category="#AI", title_vi="T", body_vi="B")])
    pub = FakePublisher()
    summary = run_pipeline(
        Settings(), fetch_fn=lambda last: _posts(11), llm=llm, publisher=pub, store=store, dry_run=True
    )
    assert summary["published"] == 1
    assert pub.sent == []
    assert store.load().last_post_id == 10


def test_init_count_transient_failure_advances_floor_to_prevent_reanchor(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    pub = FakePublisher()
    posts = _posts(10, 11, 12)

    run_pipeline(
        Settings(max_retries_per_post=3),
        fetch_fn=lambda last: posts,
        llm=FakeLLM([TransientLLMError("429")]),
        publisher=pub,
        store=store,
        init_count=2,
    )
    st = store.load()
    assert st.last_post_id == 10
    assert st.retry_counts["11"] == 1

    run_pipeline(
        Settings(max_retries_per_post=3),
        fetch_fn=lambda last: [p for p in posts if p.post_id > last],
        llm=FakeLLM(
            [
                LLMResult(keep=True, reason="ok", category="#AI", title_vi="T11", body_vi="B11"),
                LLMResult(keep=True, reason="ok", category="#AI", title_vi="T12", body_vi="B12"),
            ]
        ),
        publisher=pub,
        store=store,
        init_count=0,
    )
    assert pub.sent == [11, 12]
    assert store.load().last_post_id == 12


def test_cli_rejects_out_of_range_max_posts(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    with pytest.raises(SystemExit) as exc:
        main(["--dry-run", "--max-posts", "-1"])
    assert exc.value.code == 2


def test_pipeline_includes_halt_reason_in_summary_on_transient_failure(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    summary = run_pipeline(
        Settings(),
        fetch_fn=lambda last: _posts(11),
        llm=FakeLLM([TransientLLMError("openrouter/free:http_404:No endpoints found")]),
        publisher=FakePublisher(),
        store=store,
        dry_run=True,
    )
    assert summary["halted"] is True
    assert "No endpoints found" in summary["halt_reason"]


def test_pipeline_saves_state_incrementally_before_later_crash(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    pub = FakePublisher()
    llm = FakeLLM(
        [
            LLMResult(keep=True, reason="ok", category="#AI", title_vi="T11", body_vi="B11"),
            RuntimeError("unexpected crash"),
        ]
    )
    with pytest.raises(RuntimeError, match="unexpected crash"):
        run_pipeline(
            Settings(),
            fetch_fn=lambda last: _posts(11, 12),
            llm=llm,
            publisher=pub,
            store=store,
        )

    assert pub.sent == [11]
    assert store.load().last_post_id == 11


def test_pipeline_condenses_long_photo_post_to_fit_single_caption(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    s = store.load()
    s.last_post_id = 10
    store.save(s)

    class CondensingLLM(FakeLLM):
        def __init__(self):
            super().__init__(
                [
                    LLMResult(
                        keep=True,
                        reason="ok",
                        category="#AI",
                        title_vi="Tiêu đề",
                        body_vi="Đoạn văn rất dài. " * 100,
                    )
                ]
            )
            self.condensed_called = False

        def condense_for_caption(self, result, post, max_chars=850):
            self.condensed_called = True
            return (
                LLMResult(
                    keep=True,
                    reason=result.reason,
                    category=result.category,
                    title_vi="Tiêu đề",
                    body_vi="Tóm tắt ngắn gọn.",
                ),
                "m1:free",
            )

    class CapturingPublisher:
        def __init__(self):
            self.published_bodies = []

        def publish(self, result, post):
            self.published_bodies.append(result.body_vi)

    photo_post = SourcePost(
        post_id=11,
        url="https://t.me/ch/11",
        published_at="2026-12-11T08:00:00+00:00",
        text="Long post",
        photo_urls=["https://cdn.example/1.jpg"],
    )
    llm = CondensingLLM()
    pub = CapturingPublisher()
    run_pipeline(Settings(), fetch_fn=lambda last: [photo_post], llm=llm, publisher=pub, store=store)

    assert llm.condensed_called is True
    assert pub.published_bodies == ["Tóm tắt ngắn gọn."]
