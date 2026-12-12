"""Gemini per turn (#175): finals that come per turn with restarting interims,
the VAD silence in the setup, and typing the stable interim words. No network."""

from talktype import gemini as g


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


# As the live server sends them: a message of their own, with an empty serverContent.
ACTIVITY_END = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_END", "audioOffset": "2.040s"}}
ACTIVITY_START = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_START", "audioOffset": "0.100s"}}
GENERATION_COMPLETE = {"serverContent": {"generationComplete": True}}


def probe(**kwargs):
    """The probe of 2026-12-12: finals per turn while the audio is sent,
    interims that restart in each turn, the last turn after the end."""
    out = []
    tr = g.Transcript(**kwargs)

    def send(*events):
        for event in events:
            out.append(tr.handle(event))

    send(interim("front"), interim("front left"), final("front left"))
    send(GENERATION_COMPLETE, ACTIVITY_END)
    send(interim("front"), interim("front right"), final(" front right"))
    send(GENERATION_COMPLETE, ACTIVITY_END)
    send(interim(" rear"))
    tr.committing()
    send(final(" rear center"), GENERATION_COMPLETE)
    return tr, out


def test_turn_wise_finals_with_restarting_interims_are_not_uncertain():
    tr, out = probe()
    assert tr.final_commit == "answered"
    assert tr.flush() == "" and not tr.uncertain
    assert "".join(out) == " front left front right rear center"


def test_comparing_with_all_finals_is_what_made_it_uncertain():
    assert g.completion(["front left", "front right"], "front right") is None
    assert g.completion(["front right"], "front right") == ""


def test_the_interim_of_the_last_turn_completes_what_the_final_left_out():
    tr = g.Transcript()
    for event in (interim("front"), final("front"), GENERATION_COMPLETE):
        tr.handle(event)
    tr.committing()
    for event in (interim("rear"), interim("rear center"), final("rear"), GENERATION_COMPLETE):
        tr.handle(event)
    assert tr.flush() == " center" and not tr.uncertain


def test_activity_end_ends_a_turn_too():
    tr = g.Transcript()
    for event in (interim("a b"), final("a b"), ACTIVITY_END, interim("c d"), final("c")):
        tr.handle(event)
    assert tr.turn_finals == ["c"] and tr.last_interim == "c d"
    tr.final_commit = "answered"
    assert tr.flush() == " d" and not tr.uncertain


def test_activity_end_inside_server_content_ends_a_turn():
    tr = g.Transcript()
    tr.handle(interim("a b"))
    tr.handle(final("a b"))
    tr.handle({"serverContent": {"voiceActivity": ACTIVITY_END["voiceActivity"]}})
    assert tr.turn_finals == [] and tr.turn_words == []


def test_the_answers_turn_survives_an_activity_end_after_the_stream_end():
    tr = g.Transcript()
    tr.committing()
    tr.handle(interim("a b"))
    tr.handle(ACTIVITY_END)  # the answer's text is still being collected
    tr.handle(final("a"))
    tr.handle(GENERATION_COMPLETE)
    assert tr.flush() == " b"


def test_a_failure_adds_nothing():
    tr = g.Transcript(failed=True)
    tr.committing()
    assert tr.handle(interim("a b")) == ""
    assert tr.handle(final("a")) == " a"  # handle() maps events; the session stops writing
    assert tr.handle(GENERATION_COMPLETE) == ""
    assert tr.flush() == ""  # nothing completed after a failure


def test_a_turn_ending_after_a_failure_is_not_completed():
    # A turn that ends while recording (not the answer) after a failure.
    tr = g.Transcript(failed=True)
    assert tr.handle(interim("a b")) == ""
    assert tr.handle(final("a")) == " a"
    assert tr.handle(GENERATION_COMPLETE) == ""  # no " b" after a failure
    assert tr.flush() == ""


# --- the VAD silence in the setup ---


def test_setup_without_a_silence_has_no_realtime_input_config():
    for value in (None, 0, -5, True, "300", 1.5):
        assert "realtimeInputConfig" not in g.setup(g.DEFAULT_MODEL, None, None, value)["setup"]
    assert g.setup(g.DEFAULT_MODEL, None) == g.setup(g.DEFAULT_MODEL, None, None, None)


def test_setup_with_a_silence_asks_for_high_sensitivity_and_that_duration():
    s = g.setup(g.DEFAULT_MODEL, "de", ["ONNX"], 300)["setup"]
    assert s["realtimeInputConfig"] == {
        "automaticActivityDetection": {
            "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
            "silenceDurationMs": 300,
        }
    }
    assert s["inputAudioTranscription"]["customVocabulary"] == ["ONNX"]
    other = g.setup(g.DEFAULT_MODEL, None, None, 450)["setup"]["realtimeInputConfig"]
    assert other["automaticActivityDetection"]["silenceDurationMs"] == 450


def test_the_default_silence_is_300_ms():
    assert g.DEFAULT_SILENCE_MS == 300


# --- typing the stable interim words ---


def typing(**kwargs):
    return g.Transcript(type_interim=True, **kwargs)


def test_stable_interim_words_are_written_before_the_final():
    tr = typing()
    events = (interim("front"), interim("front left"), interim("front left rear"))
    # a word is typed when two interims agree on it (#179: the last one too);
    # the newest word, not yet confirmed, waits
    assert [tr.handle(e) for e in events] == ["", " front", " left"]
    assert tr.handle(final("front left rear center")) == " rear center"
    assert not tr.uncertain


def test_no_word_is_written_twice():
    tr = typing()
    events = (
        interim("a"), interim("a b"), interim("a b"), interim("a b c"),
        interim("a b c"), interim("a b c d"), final("a b c d"),
    )
    assert "".join(tr.handle(e) for e in events) == " a b c d"


def test_the_final_adds_only_its_words_after_the_typed_ones():
    tr = typing()
    for e in (interim("hello"), interim("hello world"), interim("hello world there")):
        tr.handle(e)
    assert tr.turn_words == ["hello", "world"]  # what two interims agree on (#179)
    assert tr.handle(final("Hello world there.")) == " there."


def test_a_final_that_stops_short_of_the_typed_words_adds_nothing_yet():
    tr = typing()
    for e in (interim("a b"), interim("a b c"), interim("a b c d")):
        tr.handle(e)
    assert tr.turn_words == ["a", "b", "c"]
    assert tr.handle(final("a b")) == "" and not tr.uncertain
    assert tr.handle(final("c d")) == " d"


def test_a_contradicting_final_is_aligned_and_uncertain():
    # #179: no longer "nothing more this turn"; the final's later words go on.
    lines = []
    tr = typing(log=lines.append)
    for e in (interim("front"), interim("front left"), interim("front left")):
        tr.handle(e)
    assert tr.handle(final("rear center")) == ""  # as long as the typed words
    assert tr.uncertain
    assert tr.handle(final("more")) == " more"
    tr.final_commit = "answered"
    tr.flush()
    assert tr.uncertain and lines
    for line in lines:
        assert not any(w in line for w in ("front", "rear", "left", "more"))
    assert any(c.isdigit() for c in lines[0])


def test_the_next_turn_starts_clean_after_a_contradiction():
    tr = typing()
    for e in (interim("a"), interim("a b"), interim("a b"), final("x y"), GENERATION_COMPLETE):
        tr.handle(e)
    assert tr.turn_words == []
    for e in (interim("c"), interim("c d"), interim("c d")):
        tr.handle(e)
    assert tr.handle(final("c d")) == ""  # both typed: two interims agreed (#179)


def test_typing_off_is_the_old_behaviour():
    tr = g.Transcript()
    events = (interim("a b"), interim("a b c"), final("a b c"))
    assert [tr.handle(e) for e in events] == ["", "", " a b c"]


def test_the_flush_after_typing_adds_the_held_back_last_word():
    tr = typing()
    tr.committing()
    for e in (interim("a b"), interim("a b c"), GENERATION_COMPLETE):
        tr.handle(e)
    assert tr.flush() == " c" and not tr.uncertain


def test_typing_stops_after_a_failure():
    tr = typing(failed=True)
    assert tr.handle(interim("a b")) == "" and tr.handle(interim("a b c")) == ""
    assert tr.handle(final("a b c")) == " a b c"  # nothing typed ahead: the whole final


def test_the_probe_with_typing_writes_each_word_once():
    tr, out = probe(type_interim=True)
    assert "".join(out) + tr.flush() == " front left front right rear center"
    assert not tr.uncertain


# --- turn ends (#175): ACTIVITY_END before the final, each turn completed ---


def test_activity_end_before_the_final_keeps_the_turn():
    tr = g.Transcript()
    tr.handle(interim("a b"))
    assert tr.feed(ACTIVITY_END) == []  # no final yet: nothing resets
    assert tr.last_interim == "a b"
    assert tr.handle(final("a b")) == " a b"
    assert tr.turn_finals == ["a b"] and not tr.uncertain


def test_activity_end_before_the_final_loses_and_repeats_nothing_with_typing():
    tr = typing()
    out = [tr.handle(e) for e in (interim("a"), interim("a b"), interim("a b"))]
    assert tr.handle(ACTIVITY_END) == ""
    assert tr.turn_words == ["a", "b"] and tr.typed_ahead
    out.append(tr.handle(final("a b c")))
    out.append(tr.handle(GENERATION_COMPLETE))
    assert "".join(out) == " a b c" and not tr.uncertain


def test_a_turn_end_writes_the_interim_words_the_final_left_out():
    tr = g.Transcript()
    out = [tr.handle(e) for e in (interim("a"), interim("a b c"), final("a"))]
    assert out == ["", "", " a"]
    assert tr.handle(GENERATION_COMPLETE) == " b c"  # before the next turn's text
    assert tr.handle(interim("d")) == "" and tr.handle(final("d")) == " d"
    assert not tr.uncertain


def test_an_activity_end_after_the_final_completes_the_turn_too():
    tr = g.Transcript()
    for e in (interim("a b c"), final("a")):
        tr.handle(e)
    assert tr.handle(ACTIVITY_END) == " b c"
    assert tr.flush() == "" and not tr.uncertain


def test_a_turn_end_whose_interim_contradicts_the_final_is_uncertain():
    lines = []
    tr = g.Transcript(log=lines.append)
    tr.handle(interim("x y z"))
    tr.handle(final("a"))
    assert tr.handle(GENERATION_COMPLETE) == "" and tr.uncertain
    assert len(lines) == 1 and "x y z" not in lines[0]


def test_every_turn_end_returns_the_marker():
    tr = g.Transcript()
    tr.handle(final("a"))
    assert tr.feed(GENERATION_COMPLETE)[-1] == ("", True)
    tr.handle(final("b"))
    assert tr.feed(ACTIVITY_END) == [("", True)]
    assert tr.feed(ACTIVITY_END) == []  # no final in this turn: no reset, no marker


def test_the_live_replay_with_and_without_typing():
    for typed_ahead in (False, True):
        tr = g.Transcript(type_interim=typed_ahead)
        out = []
        for e in (
            interim("front"), interim("front left"), interim("front left"), final("front left"),
            GENERATION_COMPLETE, ACTIVITY_END, ACTIVITY_START,
            interim("front"), interim("front right"), interim("front right"), final(" front right"),
            GENERATION_COMPLETE, ACTIVITY_END, ACTIVITY_START,
            interim(" rear"),
        ):
            out.append(tr.handle(e))
        tr.committing()
        for e in (final(" rear center"), GENERATION_COMPLETE, ACTIVITY_END):
            out.append(tr.handle(e))
        assert "".join(out) + tr.flush() == " front left front right rear center", typed_ahead
        assert not tr.uncertain
