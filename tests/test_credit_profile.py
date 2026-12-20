"""A used-up cloud credit switches the profile too, not only the engine (#246).

The fixtures are those of test_credit_session: a fake ElevenLabs stream and
batch API, no local model loaded. Here a config directory of its own holds
the profiles, and profile.yaml links to the cloud one.
"""

import os
import sys

import numpy as np
import pytest

if not os.environ.get("DISPLAY"):
    pytest.skip(
        "talktype imports pynput, which needs an X display", allow_module_level=True
    )

from test_credit_session import QUOTA, local, out_of_credit, statuses  # noqa: E402,F401
from test_elevenlabs_session import api, committed, parse  # noqa: E402,F401
from test_nemotron_pending import LOUD  # noqa: E402
from test_realtime_session import KEY  # noqa: E402
from test_realtime_session import api as realtime_api  # noqa: E402,F401
from test_replacements_session import env, wait_for  # noqa: E402,F401

from talktype import profile_cli  # noqa: E402
import talktype.app as t  # noqa: E402


@pytest.fixture
def linked(local, monkeypatch, tmp_path):  # noqa: F811
    """profile.yaml -> api/elevenlabs-live, owned by the profile; a
    local/nemotron profile to fall back to; no service restart allowed."""
    directory = tmp_path / "talktype"
    (directory / "profiles" / "api").mkdir(parents=True)
    (directory / "profiles" / "local").mkdir()
    (directory / "profiles" / "api" / "elevenlabs-live.yaml").write_text(
        "transcription:\n  stream_engine: elevenlabs-realtime\n", encoding="utf-8"
    )
    (directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  stream_engine: nemotron\n", encoding="utf-8"
    )
    os.symlink("profiles/api/elevenlabs-live.yaml", directory / "profile.yaml")
    monkeypatch.setattr(t, "CONFIG_PATH", directory / "config.yaml")
    monkeypatch.setattr(t, "profile_owns", {"stream": True, "batch": True})
    monkeypatch.setattr(t, "profile_link", "profiles/api/elevenlabs-live.yaml")
    monkeypatch.setattr(t.engines, "installed", lambda extra: True)  # every extra there

    def no_restart(*args, **kwargs):
        pytest.fail("the service was restarted or a process started")

    monkeypatch.setattr(profile_cli, "restart", no_restart)
    local.directory = directory
    return local


def active(directory):
    return profile_cli.active(directory)[0]


def refuse_batch(monkeypatch):
    def refuse(*args, **kwargs):
        raise t.CreditExhausted("API refused: quota")

    monkeypatch.setattr(t, "transcribe_api", refuse)


def dictate_in_batch(linked, monkeypatch):
    linked.env.config.stream = False
    linked.env.config.api = None
    monkeypatch.setattr(t, "uses_api_after_stop", lambda: t.config.final_engine == "api")
    refuse_batch(monkeypatch)
    monkeypatch.setattr(
        t.nemotron, "transcribe", lambda engine, audio, language=None: "Written. And the rest."
    )
    return t.transcribe(np.full(t.SAMPLE_RATE * 2, 0.05, np.float32))


def test_the_stream_path_links_the_fallback_profile(linked, capsys):
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "local/nemotron"
    assert t.config.stream_engine == "nemotron"  # the in-process switch as before
    assert "credit: elevenlabs-realtime has no credit left; profile now local/nemotron" in (
        capsys.readouterr().out
    )


def test_the_status_says_the_profile_changed(linked):
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    details = [d for s, d in linked.shown if s == "⚠️ CREDIT" and d.startswith("elevenlabs:")]
    # The stream's own failure shows `now nemotron` first; the switch's status,
    # the last, names the profile.
    assert details[-1] == "elevenlabs: Quota exceeded; profile local/nemotron"
    assert all(len(d) <= 50 for d in details)


def test_the_batch_path_links_the_fallback_profile(linked, monkeypatch, capsys):
    result = dictate_in_batch(linked, monkeypatch)
    assert result.text == "Written. And the rest."
    assert active(linked.directory) == "local/nemotron"
    assert "profile now local/nemotron" in capsys.readouterr().out


def test_the_link_is_replaced_by_a_rename_never_missing(linked, monkeypatch):
    renames = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (renames.append(str(b)), real(a, b))[1])
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert renames == [str(linked.directory / "profile.yaml")]


def test_the_rescue_is_the_same_with_the_profile_switch(linked):
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert linked.heard == ["nemotron"]
    assert t.credit_local == "nemotron"


def test_no_switch_for_an_engine_the_profile_did_not_select(linked, monkeypatch, capsys):
    monkeypatch.setattr(t, "profile_owns", {"stream": False, "batch": False})
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert t.config.stream_engine == "nemotron"  # still switched in-process
    out = capsys.readouterr().out
    assert "profile now" not in out
    assert "profile not switched" in out and "not selected by the profile" in out


def test_a_batch_account_the_profile_did_not_select_keeps_the_link(linked, monkeypatch):
    monkeypatch.setattr(t, "profile_owns", {"stream": True, "batch": False})
    dictate_in_batch(linked, monkeypatch)
    assert active(linked.directory) == "api/elevenlabs-live"


@pytest.mark.parametrize("value", ["none", "off", False, ""])
def test_none_keeps_the_in_process_switch_only(linked, value, capsys):
    linked.env.config.credit_fallback_profile = value
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert t.config.stream_engine == "nemotron"
    assert "profile now" not in capsys.readouterr().out


@pytest.mark.parametrize("value", ["none", "off", False, ""])
def test_the_parsed_opt_out_is_not_the_default_again(linked, value, monkeypatch, capsys):
    # parse_args stores `none` as None; the default profile exists and must
    # not come back for it (#246 review).
    linked.env.config.credit_fallback_profile = parse(
        monkeypatch, {"credit_fallback_profile": value}
    ).credit_fallback_profile
    assert linked.env.config.credit_fallback_profile is None
    assert t.credit_profile_name() is None
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert "profile now" not in capsys.readouterr().out


def test_a_config_without_the_setting_gets_the_default(linked):
    assert not hasattr(linked.env.config, "credit_fallback_profile")
    assert t.credit_profile_name() == "local/nemotron"


def test_a_fallback_the_next_start_rejects_is_not_linked(linked, capsys):
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  stream_engine: nemotorn\n", encoding="utf-8"
    )
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert t.config.stream_engine == "nemotron"  # this run still recovers
    out = capsys.readouterr().out
    assert "profile not switched" in out and "would not start" in out and "profile now" not in out


def test_a_fallback_needing_a_missing_extra_is_not_linked(linked, monkeypatch, capsys):
    # A cloud install: nemotron there, faster-whisper not (engines.choose).
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert "would not start" in capsys.readouterr().out


def test_the_start_up_warning_names_a_profile_that_would_not_start(linked, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")
    assert "local/nemotron" in t.credit_profile_problem()


def test_the_check_uses_the_command_line_engines(linked, monkeypatch):
    # --stream-engine on the command line stays over the fallback profile's.
    monkeypatch.setattr(t, "cli_values", {"stream_engine": "parakeet"})
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  stream_engine: nemotorn\n", encoding="utf-8"
    )
    assert t.fallback_start_problem("local/nemotron") is None


def test_a_link_changed_since_start_is_the_users_choice(linked, monkeypatch, capsys):
    (linked.directory / "profiles" / "api" / "deepgram-live.yaml").write_text(
        "transcription:\n  stream_engine: deepgram-realtime\n", encoding="utf-8"
    )
    # `talktype-profile use api/deepgram-live --no-restart` while this runs.
    profile_cli.use(linked.directory, "api/deepgram-live")
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/deepgram-live"
    assert t.config.stream_engine == "nemotron"
    out = capsys.readouterr().out
    assert "not the link TalkType started with" in out and "profile now" not in out


def test_a_link_that_was_none_at_start_is_left_alone(linked, monkeypatch):
    monkeypatch.setattr(t, "profile_link", None)
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"


def test_a_configured_profile_is_the_one_linked(linked):
    (linked.directory / "profiles" / "work.yaml").write_text("{}\n", encoding="utf-8")
    linked.env.config.credit_fallback_profile = "work"
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "work"


@pytest.mark.parametrize("name", ["local/missing", "../config", "/etc/passwd"])
def test_an_invalid_profile_only_warns_and_the_switch_works_in_process(linked, name, capsys):
    linked.env.config.credit_fallback_profile = name
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert t.config.stream_engine == "nemotron"
    assert linked.heard == ["nemotron"]
    out = capsys.readouterr().out
    assert "profile not switched" in out and "profile now" not in out
    assert not any(s == "⚠️ CREDIT" and "profile" in d for s, d in linked.shown)


def test_a_broken_profile_file_is_not_linked(linked):
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text("- a\n- b\n", encoding="utf-8")
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"


def test_a_profile_yaml_that_is_a_file_is_left_alone(linked):
    link = linked.directory / "profile.yaml"
    link.unlink()
    link.write_text("transcription: {}\n", encoding="utf-8")
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert not link.is_symlink() and t.config.stream_engine == "nemotron"


def test_already_on_the_fallback_profile_changes_nothing(linked, capsys):
    os.replace(linked.directory / "profile.yaml", linked.directory / "old")
    os.symlink("profiles/local/nemotron.yaml", linked.directory / "profile.yaml")
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "local/nemotron"
    assert "profile now" not in capsys.readouterr().out


def test_no_switch_without_the_local_fallback(linked):
    linked.env.config.credit_fallback = "error"
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"


def test_no_local_engine_loads_no_profile_switch(linked, monkeypatch):
    monkeypatch.setattr(t, "load_nemotron", lambda: (_ for _ in ()).throw(RuntimeError("no")))
    monkeypatch.setattr(t, "load_whisper_late", lambda: (_ for _ in ()).throw(RuntimeError("no")))
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"


def test_the_key_never_reaches_the_output_or_status(linked, capsys):
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    shown = " ".join(f"{a} {b}" for a, b in linked.shown)
    assert KEY not in capsys.readouterr().out + shown


# --- the start-up check and the settings


def test_a_missing_profile_is_a_start_up_warning(linked):
    linked.env.config.credit_fallback_profile = "local/missing"
    assert "local/missing" in t.credit_profile_problem()


def test_a_valid_profile_and_none_are_no_warning(linked):
    assert t.credit_profile_problem() is None
    linked.env.config.credit_fallback_profile = "none"
    assert t.credit_profile_problem() is None


def test_no_warning_when_the_fallback_is_not_local(linked):
    linked.env.config.credit_fallback_profile = "local/missing"
    linked.env.config.credit_fallback = "off"
    assert t.credit_profile_problem() is None


def test_no_warning_when_the_profile_selected_no_cloud_account(linked, monkeypatch):
    linked.env.config.credit_fallback_profile = "local/missing"
    monkeypatch.setattr(t, "profile_owns", {"stream": False, "batch": False})
    assert t.credit_profile_problem() is None


def test_the_setting_defaults_and_is_read(monkeypatch):
    assert parse(monkeypatch, {}).credit_fallback_profile == "local/nemotron"
    assert parse(monkeypatch, {"credit_fallback_profile": "none"}).credit_fallback_profile is None
    assert parse(monkeypatch, {"credit_fallback_profile": "a/b"}).credit_fallback_profile == "a/b"


def test_a_setting_that_is_not_text_is_a_config_error(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        parse(monkeypatch, {"credit_fallback_profile": 3})
    assert "credit_fallback_profile" in capsys.readouterr().err


def test_parse_args_decides_what_the_profile_selected(monkeypatch):
    monkeypatch.setattr(t, "profile_keys", {"stream_engine", "api_url"})
    monkeypatch.setattr(t, "profile_linked", True)
    parse(monkeypatch, {})
    assert t.profile_owns == {"stream": True, "batch": True}
    monkeypatch.setattr(t, "profile_linked", False)  # $TALKTYPE_PROFILE or --profile
    parse(monkeypatch, {})
    assert t.profile_owns == {"stream": False, "batch": False}


def test_a_flag_takes_the_engine_from_the_profile(monkeypatch):
    monkeypatch.setattr(t, "profile_keys", {"stream_engine"})
    monkeypatch.setattr(t, "profile_linked", True)
    monkeypatch.setattr(t, "load_config_file", lambda: {"transcription": {}})
    monkeypatch.setattr(sys, "argv", ["talktype", "--stream-engine", "elevenlabs-realtime"])
    t.parse_args()
    assert t.profile_owns["stream"] is False


def config_dir_with(monkeypatch, tmp_path, base, profile, argv=()):
    directory = tmp_path / "talktype"
    (directory / "profiles").mkdir(parents=True)
    (directory / "config.yaml").write_text(base, encoding="utf-8")
    (directory / "profiles" / "p.yaml").write_text(profile, encoding="utf-8")
    os.symlink("profiles/p.yaml", directory / "profile.yaml")
    monkeypatch.setattr(t, "CONFIG_PATH", directory / "config.yaml")
    monkeypatch.setattr(t, "PROFILE_PATH", directory / "profile.yaml")
    monkeypatch.delenv("TALKTYPE_PROFILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["talktype", *argv])
    t.parse_args()
    return t.profile_owns["batch"]


ELEVEN = "https://api.elevenlabs.io/v1/speech-to-text"


def test_a_profile_without_an_endpoint_does_not_own_the_base_api(monkeypatch, tmp_path):
    base = f"transcription:\n  final_engine: api\n  api_url: {ELEVEN}\n  api_key_env: K\n"
    assert config_dir_with(monkeypatch, tmp_path, base, "transcription:\n  mode: local\n") is False


def test_a_profile_with_its_own_endpoint_owns_the_batch_account(monkeypatch, tmp_path):
    base = "transcription:\n  api_key_env: K\n"
    profile = f"transcription:\n  api_url: {ELEVEN}\n"
    assert config_dir_with(monkeypatch, tmp_path, base, profile) is True


def test_a_key_flag_makes_the_account_the_command_lines(monkeypatch, tmp_path):
    profile = f"transcription:\n  api_url: {ELEVEN}\n"
    owned = config_dir_with(monkeypatch, tmp_path, "{}\n", profile, ["--api-key-env", "OTHER"])
    assert owned is False


def test_load_config_file_records_a_linked_profile(monkeypatch, tmp_path):
    directory = tmp_path / "talktype"
    (directory / "profiles").mkdir(parents=True)
    (directory / "profiles" / "p.yaml").write_text(
        "transcription:\n  stream_engine: nemotron\n  api_url: https://x.example/v1\n",
        encoding="utf-8",
    )
    os.symlink("profiles/p.yaml", directory / "profile.yaml")
    monkeypatch.setattr(t, "CONFIG_PATH", directory / "config.yaml")
    monkeypatch.setattr(t, "PROFILE_PATH", directory / "profile.yaml")
    monkeypatch.delenv("TALKTYPE_PROFILE", raising=False)
    monkeypatch.setattr(sys, "argv", ["talktype"])
    t.load_config_file()
    assert t.profile_linked is True and t.profile_keys == {"stream_engine", "api_url"}
    monkeypatch.setenv("TALKTYPE_PROFILE", str(directory / "profiles" / "p.yaml"))
    t.load_config_file()
    assert t.profile_linked is False


def test_a_malformed_fallback_key_is_a_problem_never_an_exception(linked, capsys):
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  stream_engine: nemotron\n  api_key_env: 123\n", encoding="utf-8"
    )
    assert "api_key_env must be text" in t.fallback_start_problem("local/nemotron")
    assert "local/nemotron" in t.credit_profile_problem()  # the banner warns, no crash
    t.transcribe_and_paste(LOUD, out_of_credit(linked))  # edited during a run
    assert active(linked.directory) == "api/elevenlabs-live"
    assert t.config.stream_engine == "nemotron"  # the rescue still ran
    assert "profile not switched" in capsys.readouterr().out


def test_an_unexpected_error_in_the_check_is_only_a_problem(linked, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise KeyError("secret-text")

    monkeypatch.setattr(t.engines, "choose", boom)
    problem = t.fallback_start_problem("local/nemotron")
    assert problem == "could not be checked (KeyError)" and "secret-text" not in problem
    t.transcribe_and_paste(LOUD, out_of_credit(linked))
    assert active(linked.directory) == "api/elevenlabs-live"
    assert "secret-text" not in capsys.readouterr().out


def test_an_api_only_fallback_needs_no_local_engine(linked, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  mode: api\n  api_url: http://localhost:8002/transcribe\n",
        encoding="utf-8",
    )
    assert t.fallback_start_problem("local/nemotron") is None


def test_an_api_flag_makes_the_start_api_only(linked, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")
    monkeypatch.setattr(t, "cli_values", {"api": "http://localhost:8002/transcribe"})
    assert t.fallback_start_problem("local/nemotron") is None


PROVIDER = f"providers:\n  eleven:\n    api_url: {ELEVEN}\n    api_key_env: K\n"


@pytest.mark.parametrize("blank", ["", " null", " ''"])
def test_a_blank_base_url_does_not_stop_the_profiles_provider(monkeypatch, tmp_path, blank):
    base = f"transcription:\n  api_url:{blank}\n{PROVIDER}"
    profile = "transcription:\n  provider: eleven\n  final_engine: api\n"
    assert config_dir_with(monkeypatch, tmp_path, base, profile) is True


def test_a_real_base_url_still_beats_the_profiles_provider(monkeypatch, tmp_path):
    base = f"transcription:\n  api_url: {ELEVEN}\n  api_key_env: K\n{PROVIDER}"
    profile = "transcription:\n  provider: eleven\n"
    assert config_dir_with(monkeypatch, tmp_path, base, profile) is False


def write_profile(linked, name, text):
    path = linked.directory / "profiles" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


DEEPGRAM = "transcription:\n  stream_engine: deepgram-realtime\n"


def test_a_retained_url_flag_the_start_rejects_blocks_the_link(linked, monkeypatch):
    # #272: the flag is accepted while Deepgram is inactive, but a restart with
    # the fallback selecting Deepgram would refuse its https:// URL.
    write_profile(linked, "api/deepgram-live", DEEPGRAM)
    monkeypatch.setattr(t, "cli_values", {"deepgram_realtime_url": "https://api.deepgram.com/v1/listen"})
    problem = t.fallback_start_problem("api/deepgram-live")
    assert problem and "deepgram_realtime_url must be a wss://" in problem


def test_a_retained_url_flag_the_start_accepts_still_links(linked, monkeypatch):
    write_profile(linked, "api/deepgram-live", DEEPGRAM)
    monkeypatch.setattr(t, "cli_values", {"deepgram_realtime_url": "wss://api.deepgram.com/v1/listen"})
    assert t.fallback_start_problem("api/deepgram-live") is None


def test_a_configured_url_with_a_bad_scheme_blocks_the_link(linked):
    write_profile(
        linked, "api/deepgram-live",
        DEEPGRAM + "  deepgram_realtime_url: https://api.deepgram.com/v1/listen\n",
    )
    assert "must be a wss://" in t.fallback_start_problem("api/deepgram-live")


def test_unsupported_elevenlabs_options_block_a_streaming_fallback(linked, monkeypatch):
    write_profile(
        linked, "api/eleven-flag",
        "transcription:\n  streaming: true\n  stream_engine: elevenlabs-realtime\n",
    )
    url = "wss://api.elevenlabs.io/v1/speech-to-text/realtime?entity_redaction=pii"
    monkeypatch.setattr(t, "cli_values", {"elevenlabs_realtime_url": url})
    assert "not supported" in t.fallback_start_problem("api/eleven-flag")


def test_an_unmatched_ipv6_bracket_refuses_an_api_only_fallback(linked, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  mode: api\n  api_url: http://[::1:8002/transcribe\n",
        encoding="utf-8",
    )
    problem = t.fallback_start_problem("local/nemotron")
    assert problem and "api_url" in problem


def test_a_key_flag_of_this_run_does_not_approve_the_fallback(linked, monkeypatch):
    monkeypatch.delenv("UNSET_FALLBACK_KEY", raising=False)
    monkeypatch.setattr(t.engines, "installed", lambda extra: extra != "local")  # no Whisper to fall to
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  streaming: true\n  stream_engine: elevenlabs-realtime\n"
        "  api_key_env: UNSET_FALLBACK_KEY\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(t.config, "api_key_command", "echo from-the-flag", raising=False)
    monkeypatch.setattr(t.config, "api_key_env", None, raising=False)
    assert t.fallback_start_problem("local/nemotron")  # the next start has no flag


def test_a_key_the_profile_names_still_approves(linked, monkeypatch):
    monkeypatch.setenv("SET_FALLBACK_KEY", "k")
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  streaming: true\n  stream_engine: elevenlabs-realtime\n"
        "  api_key_env: SET_FALLBACK_KEY\n",
        encoding="utf-8",
    )
    assert t.fallback_start_problem("local/nemotron") is None


def test_an_unused_malformed_api_url_does_not_refuse_a_local_fallback(linked, monkeypatch):
    monkeypatch.setattr(t.engines, "installed", lambda extra: True)
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  final_engine: whisper\n  api_url: http://[::1:8002/transcribe\n",
        encoding="utf-8",
    )
    assert t.fallback_start_problem("local/nemotron") is None  # start-up never parses it


def test_a_provider_with_only_a_malformed_url_cannot_key_the_fallback_stream(linked, monkeypatch):
    monkeypatch.setenv("SET_FALLBACK_KEY", "k")
    (linked.directory / "config.yaml").write_text(
        "providers:\n  deep:\n    api_url: https://[::1/v1/listen\n    api_key_env: SET_FALLBACK_KEY\n",
        encoding="utf-8",
    )
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  provider: deep\n  streaming: true\n  stream_engine: deepgram-realtime\n",
        encoding="utf-8",
    )
    problem = t.fallback_start_problem("local/nemotron")
    assert problem and "cannot key" in problem  # the next start exits with this


def test_a_stream_url_flag_of_this_run_decides_the_fallback_host(linked, monkeypatch):
    monkeypatch.setenv("SET_FALLBACK_KEY", "k")
    (linked.directory / "config.yaml").write_text(
        "providers:\n  deep:\n    api_url: https://api.deepgram.com/v1/listen\n    api_key_env: SET_FALLBACK_KEY\n",
        encoding="utf-8",
    )
    (linked.directory / "profiles" / "local" / "nemotron.yaml").write_text(
        "transcription:\n  provider: deep\n  streaming: true\n  stream_engine: deepgram-realtime\n"
        "  deepgram_realtime_url: wss://proxy.example/v1/listen\n",
        encoding="utf-8",
    )
    assert t.fallback_start_problem("local/nemotron")  # the proxy host is not Deepgram's
    monkeypatch.setattr(t, "cli_values", {"deepgram_realtime_url": "wss://api.deepgram.com/v1/listen"})
    assert t.fallback_start_problem("local/nemotron") is None  # as provider_after_args: the flag wins


def test_decide_profile_owns_keeps_a_given_stream_url_flag(monkeypatch):
    class Args:
        deepgram_realtime_url = "wss://api.deepgram.com/v1/listen"
        mistral_realtime_url = "wss://elsewhere/"

    t.decide_profile_owns({"deepgram_realtime_url"}, Args())
    assert t.cli_values == {"deepgram_realtime_url": "wss://api.deepgram.com/v1/listen"}
