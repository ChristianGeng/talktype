"""Which Soniox key the comparison sends (#227): the project key, never the
balance's organization key."""

import datetime as dt

from talktype import usage

DAY = dt.date(2026, 12, 14)
FIRST = dt.date(2026, 12, 8)
PROJECT_KEY = "snx_proj_0123456789"
ORG_KEY = "snx_org_0123456789"


def stream(**extra):
    return {"stream_engine": "soniox-realtime", **extra}


def test_compare_sends_the_project_key_and_the_balance_the_organization_key(
    monkeypatch,
):
    monkeypatch.setenv("SX_ORG", ORG_KEY)
    monkeypatch.setenv("SX_PROJECT", PROJECT_KEY)
    config = {
        "transcription": stream(api_key_env="SX_PROJECT"),
        "usage": {"soniox_key_env": "SX_ORG"},
    }
    settings = usage.settings(config)
    assert settings["soniox_key_env"] == "SX_ORG"
    assert settings["soniox_usage_key_env"] == "SX_PROJECT"
    seen = []

    def soniox(key, first, last, timeout):
        seen.append(key)
        return {}

    usage.compare(settings, {"soniox"}, [], FIRST, DAY, queries={"soniox": soniox})
    assert seen == [PROJECT_KEY]
    assert usage.key_for("soniox", settings).get() == ORG_KEY


def test_an_organization_key_alone_is_never_sent_to_the_usage_summary(monkeypatch):
    monkeypatch.setenv("SX_ORG", ORG_KEY)
    seen = []
    settings = usage.settings({"usage": {"soniox_key_env": "SX_ORG"}})
    lines = usage.compare(
        settings,
        {"soniox"},
        [],
        FIRST,
        DAY,
        queries={"soniox": lambda *a, **k: seen.append(a)},
    )
    assert seen == []
    assert lines == ["Soniox: set usage.soniox_usage_key_command to compare"]
    assert ORG_KEY not in "".join(lines)


def test_an_explicit_usage_key_wins_over_the_stream_key():
    config = {
        "transcription": stream(api_key_env="SX_STREAM"),
        "usage": {"soniox_usage_key_env": "SX_USAGE"},
    }
    assert usage.settings(config)["soniox_usage_key_env"] == "SX_USAGE"


def test_a_local_servers_stream_key_is_no_usage_key():
    config = {
        "transcription": stream(
            soniox_realtime_url="ws://localhost:9000/x", api_key_env="LOCAL_KEY"
        )
    }
    assert "soniox_usage_key_env" not in usage.settings(config)


def test_the_usage_keys_are_checked_as_text():
    import pytest

    with pytest.raises(ValueError, match="must be text"):
        usage.settings({"usage": {"soniox_usage_key_command": " "}})


def test_an_api_profile_keeps_its_key_from_soniox():
    # api_key_* belongs to the API there, maybe another vendor's.
    for extra in (dict(mode="api"), dict(api_url="https://api.example.com/v1")):
        config = dict(transcription=stream(api_key_env="OTHER_VENDOR", **extra))
        found = usage.settings(config)
        assert "soniox_usage_key_env" not in found
        assert "soniox_key_env" not in found
