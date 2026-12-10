from pathlib import Path

from mlnews.config import Settings
from mlnews.models import PostRecord
from mlnews.state import StateStore


def test_settings_from_env_parses_models_and_defaults(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setenv("TG_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TARGET_CHANNEL_ID", "@vn_ai_news")
    monkeypatch.setenv("OPENROUTER_MODELS", "model/a:free, model/b:free")
    monkeypatch.setenv("MAX_POSTS_PER_RUN", "5")
    monkeypatch.setenv("INCLUDE_SOURCE_LINK", "false")
    monkeypatch.setenv("CHANNEL_TAG", "@my_vn_channel")

    s = Settings.from_env()
    assert s.openrouter_models == ["model/a:free", "model/b:free"]
    assert s.max_posts_per_run == 5
    assert s.include_source_link is False
    assert s.channel_tag == "@my_vn_channel"
    assert s.source_channel == "ai_machinelearning_big_data"
    assert s.max_retries_per_post == 3


def test_state_store_roundtrip_caps_recent_posts_and_clears_retry(tmp_path: Path):
    store = StateStore(tmp_path / "state.json")
    state = store.load()
    assert state.last_post_id == 0

    assert store.record_retry(state, 100) == 1
    assert store.record_retry(state, 100) == 2

    for i in range(1, 215):
        store.record_result(state, PostRecord(post_id=i, status="published", model_used="m1"))
    store.save(state)

    loaded = store.load()
    assert loaded.last_post_id == 214
    assert len(loaded.recent_posts) == 200
    assert loaded.recent_posts[0].post_id == 15
    assert "100" not in loaded.retry_counts
