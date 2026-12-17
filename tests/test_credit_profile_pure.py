"""The profile follows the engine after a used-up credit (#246): the pure part."""

import pytest

from talktype import credit


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, "local/nemotron"),
        ("local/nemotron", "local/nemotron"),
        ("  work/whisper ", "work/whisper"),
        ("none", None),
        ("off", None),
        (False, None),
        ("", None),
    ],
)
def test_the_fallback_profile_setting(value, expected):
    assert credit.profile_setting(value) == expected


@pytest.mark.parametrize("value", [3, ["local/nemotron"], True])
def test_the_fallback_profile_must_be_text(value):
    with pytest.raises(ValueError, match="credit_fallback_profile"):
        credit.profile_setting(value)


def test_default_profile_is_local_nemotron():
    assert credit.DEFAULT_PROFILE == "local/nemotron"


@pytest.mark.parametrize(
    "kind, keys, linked, given, expected",
    [
        ("stream", {"stream_engine"}, True, set(), True),
        ("stream", {"stream_engine"}, False, set(), False),  # env / --profile
        ("stream", {"stream_engine"}, True, {"stream_engine"}, False),  # the flag
        ("stream", set(), True, set(), False),  # config.yaml's engine
        ("stream", {"api_url"}, True, set(), False),
        ("batch", {"api_url"}, True, set(), True),
        ("batch", {"provider"}, True, set(), True),
        # How an endpoint is used is not which account it is (#246 review).
        ("batch", {"final_engine"}, True, set(), False),
        ("batch", {"mode"}, True, set(), False),
        ("batch", {"api_url"}, True, {"api"}, False),
        ("batch", {"api_url"}, True, {"final_engine"}, True),
        # A key from the command line is another account than the profile's.
        ("batch", {"api_url"}, True, {"api_key_env"}, False),
        ("batch", {"provider"}, True, {"api_key_command"}, False),
        ("batch", {"api_url"}, False, set(), False),
        ("batch", {"stream_engine"}, True, set(), False),
    ],
)
def test_the_profile_owns_what_it_selected(kind, keys, linked, given, expected):
    assert credit.profile_selected(kind, keys, linked, given) is expected


def test_a_base_url_beats_the_profiles_provider_but_not_its_url():
    base = {"api_url"}
    assert credit.profile_selected("batch", {"provider"}, True, set(), base) is False
    assert credit.profile_selected("batch", {"provider"}, True, set(), {"provider"}) is True
    assert credit.profile_selected("batch", {"api_url"}, True, set(), base) is True


def test_the_status_names_the_profile():
    detail = credit.status_detail(
        "elevenlabs-realtime", "nemotron", "quota exceeded", profile="local/nemotron"
    )
    assert detail == "elevenlabs: quota exceeded; profile local/nemotron"
    assert len(detail) <= credit.STATUS_CHARS


def test_a_long_profile_name_drops_the_reason_not_the_profile():
    detail = credit.status_detail(
        "elevenlabs-realtime", "nemotron", "quota exceeded", profile="a/very/deep/profile/name"
    )
    assert detail == "elevenlabs credit used up; profile a/very/deep/profile/name"


def test_the_status_is_unchanged_without_a_profile():
    assert credit.status_detail("soniox-realtime", "whisper", "") == "soniox credit used up; now whisper"


def test_the_profile_line_names_the_engine_and_the_profile_only():
    assert (
        credit.profile_line("elevenlabs-realtime", "local/nemotron")
        == "credit: elevenlabs-realtime has no credit left; profile now local/nemotron"
    )
