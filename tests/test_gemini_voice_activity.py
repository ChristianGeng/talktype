"""Gemini voiceActivity as the live server sends it, ACTIVITY_END next to a
final, and silence_ms() (#175). The live shape: its own message with an
empty serverContent. No network, no display."""

from talktype import gemini as g

ACTIVITY_END = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_END", "audioOffset": "2.040s"}}
ACTIVITY_START = {"serverContent": {}, "voiceActivity": {"type": "ACTIVITY_START", "audioOffset": "0.100s"}}
GENERATION_COMPLETE = {"serverContent": {"generationComplete": True}}


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


def with_activity(content):
    """A final and an ACTIVITY_END in one message."""
    return {**content, "voiceActivity": ACTIVITY_END["voiceActivity"]}


def test_voice_activity_type_is_read_and_the_old_key_is_a_fallback():
    for key in ("type", "voiceActivityType"):
        tr = g.Transcript()
        tr.handle(interim("a b"))
        tr.handle(final("a b"))
        tr.handle({"serverContent": {}, "voiceActivity": {key: "ACTIVITY_END"}})
        assert tr.last_interim == "" and tr.turn_prev == [] and tr.turn_finals == [], key


def test_activity_start_changes_nothing():
    tr = g.Transcript(type_interim=True)
    for e in (interim("a"), interim("a b"), interim("a b")):
        tr.handle(e)
    before = (tr.last_interim, list(tr.turn_words), list(tr.turn_prev), tr.typed_ahead)
    assert tr.handle(ACTIVITY_START) == ""
    assert (tr.last_interim, tr.turn_words, tr.turn_prev, tr.typed_ahead) == before


def test_the_live_sequence_ends_the_turn_and_the_next_interim_is_fresh():
    tr = g.Transcript()
    for e in (interim("front left"), final("front left"), GENERATION_COMPLETE, ACTIVITY_END,
              ACTIVITY_START, interim("front right"), final("front right")):
        tr.handle(e)
    tr.final_commit = "answered"
    assert tr.flush() == "" and not tr.uncertain


def test_an_activity_end_next_to_a_final_does_not_write_it_twice_with_typing():
    tr = g.Transcript(type_interim=True)
    out = [tr.handle(e) for e in (interim("front"), interim("front left"), interim("front left"))]
    assert "".join(out) == " front left"  # two interims agree, the last word too (#179)
    out.append(tr.handle(with_activity(final("front left"))))
    assert "".join(out) == " front left"  # not " front front left"
    assert tr.turn_finals == [] and not tr.uncertain  # the turn ended after the final


def test_an_activity_end_next_to_a_final_without_typing():
    tr = g.Transcript()
    assert tr.handle(interim("a b")) == ""
    assert tr.handle(with_activity(final("a b"))) == " a b"
    assert tr.turn_finals == [] and tr.turn_words == []  # ended after the final
    tr.final_commit = "answered"
    assert tr.flush() == "" and not tr.uncertain


def test_silence_ms_takes_only_a_positive_whole_number():
    assert g.silence_ms(300) == 300
    for value in ("300", 300.0, 1.5, True, False, 0, -1, None, [300]):
        assert g.silence_ms(value) is None, value
