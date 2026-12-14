"""text.verbatim (#188): the providers' own switches for filler words and
disfluencies, in the request modules. No pynput, no X: pure functions."""

import json
import urllib.parse

from talktype import capabilities, comparison
from talktype import deepgram as d
from talktype import elevenlabs as el
from talktype import speechmatics as sm


def query(url):
    return urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)


# --- ElevenLabs realtime: no_verbatim in the query ---


def test_elevenlabs_stream_is_verbatim_by_default():
    assert "no_verbatim" not in dict(
        query(el.stream_url(el.DEFAULT_URL, el.DEFAULT_MODEL, "de"))
    )


def test_elevenlabs_stream_asks_for_no_verbatim_when_off():
    got = query(el.stream_url(el.DEFAULT_URL, el.DEFAULT_MODEL, "de", verbatim=False))
    assert got.count(("no_verbatim", "true")) == 1


def test_elevenlabs_stream_keeps_the_urls_own_no_verbatim():
    base = el.DEFAULT_URL + "?no_verbatim=false"
    for verbatim in (True, False):
        got = query(el.stream_url(base, el.DEFAULT_MODEL, "de", verbatim=verbatim))
        assert [v for k, v in got if k == "no_verbatim"] == ["false"]


# --- ElevenLabs batch (retry, final_engine api): the form ---


def test_elevenlabs_form_is_unchanged_by_default():
    assert el.form(None, "en") == [("model_id", "scribe_v2"), ("language_code", "en")]


def test_elevenlabs_form_asks_for_no_verbatim_and_no_tags_when_off():
    fields = el.form(None, "en", verbatim=False)
    assert ("no_verbatim", "true") in fields
    assert ("tag_audio_events", "false") in fields
    assert fields[:2] == [("model_id", "scribe_v2"), ("language_code", "en")]


# --- Deepgram: filler_words=false, stream and pre-recorded ---


def test_deepgram_urls_are_unchanged_by_default():
    assert "filler_words" not in dict(
        query(d.stream_url(d.DEFAULT_URL, "nova-3", "de"))
    )
    listen = "https://api.deepgram.com/v1/listen"
    assert "filler_words" not in dict(query(d.listen_url(listen, None, "de")))


def test_deepgram_urls_ask_for_no_filler_words_when_off():
    got = query(d.stream_url(d.DEFAULT_URL, "nova-3", "de", verbatim=False))
    assert got.count(("filler_words", "false")) == 1
    listen = "https://api.deepgram.com/v1/listen"
    assert ("filler_words", "false") in query(
        d.listen_url(listen, None, "de", verbatim=False)
    )


def test_deepgram_keeps_the_urls_own_filler_words():
    base = d.DEFAULT_URL + "?filler_words=true"
    got = query(d.stream_url(base, "nova-3", "de", verbatim=False))
    assert [v for k, v in got if k == "filler_words"] == ["true"]
    listen = "https://api.deepgram.com/v1/listen?filler_words=true"
    got = query(d.listen_url(listen, None, "de", verbatim=False))
    assert [v for k, v in got if k == "filler_words"] == ["true"]


# --- capabilities and the README table ---


def test_capabilities_name_the_switch_each_provider_has():
    switch = {name: e.verbatim_switch for name, e in capabilities.ENTRIES.items()}
    assert switch["elevenlabs-realtime"] == switch["elevenlabs-api"] == "no_verbatim"
    assert switch["deepgram-realtime"] == switch["deepgram-api"] == "filler_words"
    assert switch["speechmatics-realtime"] == switch["speechmatics-api"] == "remove_disfluencies"
    others = set(switch) - {
        "elevenlabs-realtime",
        "elevenlabs-api",
        "deepgram-realtime",
        "deepgram-api",
        "speechmatics-realtime",
        "speechmatics-api",
    }
    assert {switch[name] for name in others} == {None}
    for entry in capabilities.ENTRIES.values():
        assert entry.verbatim_switch in capabilities.VERBATIM_SWITCHES + (None,)


def test_the_switch_named_is_the_one_the_modules_send():
    sent = {
        "elevenlabs-realtime": dict(
            query(el.stream_url(el.DEFAULT_URL, el.DEFAULT_MODEL, None, verbatim=False))
        ),
        "elevenlabs-api": dict(el.form(None, None, verbatim=False)),
        "deepgram-realtime": dict(
            query(d.stream_url(d.DEFAULT_URL, "nova-3", None, verbatim=False))
        ),
        "deepgram-api": dict(
            query(
                d.listen_url(
                    "https://api.deepgram.com/v1/listen", None, None, verbatim=False
                )
            )
        ),
    }
    for name, params in sent.items():
        assert capabilities.ENTRIES[name].verbatim_switch in params
    # Speechmatics: a field of transcription_config, the same in both.
    live = sm.start_recognition("enhanced", "en", [], verbatim=False)["transcription_config"]
    batch = json.loads(sm.job_config(None, "en", [], verbatim=False))["transcription_config"]
    for name, settings in (("speechmatics-realtime", live), ("speechmatics-api", batch)):
        switch = capabilities.ENTRIES[name].verbatim_switch
        assert settings["transcript_filtering_config"] == {switch: True}


def test_the_comparison_table_has_a_verbatim_column():
    assert "`verbatim: false`" in comparison.COLUMNS
    rows = {e.name: comparison.row(e) for e in capabilities.ENTRIES.values()}
    i = comparison.COLUMNS.index("`verbatim: false`")
    assert rows["elevenlabs-realtime"][i] == "`no_verbatim`"
    assert rows["deepgram-realtime"][i] == "`filler_words=false`"
    assert rows["speechmatics-realtime"][i] == "`remove_disfluencies`"
    assert rows["gemini-realtime"][i] == "none"
