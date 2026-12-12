"""Interim words typed outside Emacs for Deepgram and ElevenLabs (#186).

`talktype.interim` holds the engine-independent rule Gemini uses since
#175/#179 (`agreed`, `aligned`, `completion`) and `Segment`, the words of
one stretch of speech typed ahead of its final; deepgram.Transcript and
elevenlabs.Transcript apply it with `type_interim`. No X, no audio.
"""

from talktype import deepgram as d
from talktype import elevenlabs as el
from talktype import gemini as g
from talktype import interim as i


def results(text, is_final=True):
    return {
        "type": "Results",
        "is_final": is_final,
        "speech_final": False,
        "channel": {"alternatives": [{"transcript": text, "words": []}]},
    }


def dinterim(text):
    return results(text, is_final=False)


def partial(text):
    return {"message_type": "partial_transcript", "text": text}


def committed(text):
    return {"message_type": "committed_transcript", "text": text}


def run(tr, events):
    return "".join(tr.handle(e) for e in events)


# --- the shared rule ---


def test_gemini_uses_the_shared_rule():
    # Moved, not copied: Gemini's behaviour can't drift from the others'.
    assert (
        g.agreed is i.agreed and g.aligned is i.aligned and g.completion is i.completion
    )


def test_a_segment_types_the_agreed_words_then_the_finals_rest():
    seg = i.Segment(on=True)
    assert seg.interim("Ich") == ""
    assert seg.interim("Ich glaube") == "Ich"
    assert seg.interim("Ich glaube da") == "glaube"
    assert seg.final("Ich glaube, da kann") == "da kann"
    assert not seg.uncertain


def test_a_segment_off_types_nothing_and_writes_the_whole_final():
    seg = i.Segment()
    assert seg.interim("a") == "" and seg.interim("a b") == ""
    assert seg.final("a b c.") == "a b c."


def test_typed_words_beyond_the_final_carry_into_the_next_segment():
    seg = i.Segment(on=True)
    seg.interim("a b c")
    assert seg.interim("a b c d") == "a b c"
    assert seg.final("a b") == ""  # covered: c was typed ahead of the next final
    seg.interim("c d")
    assert seg.interim("c d e") == "d"  # c is not typed twice
    assert seg.final("c d e.") == "e."
    assert not seg.uncertain


def test_a_contradicting_final_is_aligned_and_uncertain():
    lines = []
    seg = i.Segment(on=True, log=lines.append, name="deepgram")
    seg.interim("einzugeben und")
    assert seg.interim("einzugeben und schau") == "einzugeben und"
    assert seg.final("einzu geben und schau.") == "schau."
    assert seg.uncertain
    assert lines and "einzu" not in lines[0] and "deepgram" in lines[0]


def test_catch_up_types_the_words_agreed_before_typing_was_on():
    seg = i.Segment()
    seg.interim("a b")
    seg.interim("a b c")
    seg.on = True
    assert seg.catch_up() == "a b"  # c is in one interim only
    assert seg.catch_up() == ""  # once


# --- Deepgram: an interim covers the segment since the last is_final ---


def test_deepgram_off_types_only_finals():
    tr = d.Transcript()
    assert (
        run(tr, [dinterim("Ich"), dinterim("Ich glaube"), results("Ich glaube.")])
        == " Ich glaube."
    )


def test_deepgram_types_interim_words_while_you_speak_and_nothing_twice():
    tr = d.Transcript(type_interim=True)
    out = [
        tr.handle(e)
        for e in (
            dinterim("Ich"),
            dinterim("Ich glaube"),
            dinterim("Ich glaube da"),
            results("Ich glaube, da kann"),
            dinterim("auch"),
            dinterim("auch nichts"),
            dinterim("auch nichts kommen"),
            results("auch nichts kommen, oder?"),
        )
    ]
    assert out == [
        "",
        " Ich",
        " glaube",
        " da kann",
        "",
        " auch",
        " nichts",
        " kommen, oder?",
    ]
    assert "".join(out) == " Ich glaube da kann auch nichts kommen, oder?"
    assert not tr.uncertain


def test_deepgram_an_interim_after_a_final_starts_a_new_segment():
    tr = d.Transcript(type_interim=True)
    run(tr, [dinterim("one two"), dinterim("one two"), results("one two.")])
    # "three" alone in two interims: agreed in the new segment, typed once.
    assert run(tr, [dinterim("three"), dinterim("three")]) == " three"
    assert (
        tr.handle(results("three.")) == ""
    )  # the final adds only its punctuation, dropped


def test_deepgram_a_contradicting_final_loses_no_word():
    tr = d.Transcript(type_interim=True)
    out = run(
        tr,
        [
            dinterim("einzugeben und"),
            dinterim("einzugeben und schau"),
            results("einzu geben und schau."),
        ],
    )
    assert out == " einzugeben und schau."
    assert tr.uncertain


def test_deepgram_catch_up():
    tr = d.Transcript()
    run(tr, [dinterim("a b"), dinterim("a b c")])
    tr.type_interim = True
    assert tr.catch_up() == [(" a b", False)]


def test_deepgram_the_utterance_end_still_ends_a_turn():
    tr = d.Transcript(type_interim=True)
    assert tr.feed({"type": "UtteranceEnd"}) == [("", True)]


# --- ElevenLabs: partial transcripts per segment, committed ones end it ---


def test_elevenlabs_off_types_only_committed_text():
    tr = el.Transcript()
    assert tr.feed(partial("a")) == [] and tr.feed(partial("a b")) == []
    assert tr.feed(committed("a b.")) == [(" a b.", True)]


def test_elevenlabs_types_partial_words_and_the_commit_writes_the_rest():
    tr = el.Transcript(type_interim=True)
    out = []
    for e in (partial("Hello"), partial("Hello world"), partial("Hello world how")):
        out += tr.feed(e)
    out += tr.feed(committed("Hello world, how are you?"))
    assert out == [(" Hello", False), (" world", False), (" how are you?", True)]
    assert not tr.uncertain


def test_elevenlabs_a_commit_of_only_typed_words_still_ends_the_turn():
    tr = el.Transcript(type_interim=True)
    tr.feed(partial("a b"))
    tr.feed(partial("a b"))
    assert tr.feed(committed("a b")) == [("", True)]


def test_elevenlabs_catch_up():
    tr = el.Transcript()
    tr.feed(partial("a b"))
    tr.feed(partial("a b"))
    tr.type_interim = True
    assert tr.catch_up() == [(" a b", False)]


def test_elevenlabs_never_types_a_word_still_being_spoken():
    tr = el.Transcript(type_interim=True)
    out = tr.feed(partial("Hello wor-")) + tr.feed(partial("Hello wor-"))
    assert out == [(" Hello", False)]  # "wor-" is cut off, even when repeated
    out = tr.feed(partial("Hello world")) + tr.feed(partial("Hello world how"))
    assert out == [(" world", False)]
    assert tr.feed(committed("Hello world, how?")) == [(" how?", True)]


# --- review of #187 ---


def typed_ahead(seg, text):
    seg.interim(text)
    return seg.interim(text)


def test_an_empty_final_drops_the_typed_words_and_blocks_nothing():
    # Claude's repro: Deepgram sends an empty is_final after silence.
    seg = i.Segment(on=True)
    seg.interim("hello world")
    assert seg.interim("hello world now") == "hello world"
    assert seg.final("") == ""
    seg.interim("next one")
    assert seg.interim("next one here") == "next one"  # not blocked by a stale carry
    assert seg.final("next one here") == "here"


def test_a_carry_the_next_final_does_not_repeat_loses_none_of_its_words():
    # CodeRabbit: "gamma" carried, the next final starts elsewhere.
    seg = i.Segment(on=True)
    assert typed_ahead(seg, "alpha beta gamma") == "alpha beta gamma"
    assert seg.final("alpha beta") == ""
    assert seg.final("delta epsilon zeta") == "delta epsilon zeta"
    assert seg.uncertain


def test_a_revised_carried_word_loses_nothing():
    seg = i.Segment(on=True)
    typed_ahead(seg, "alpha beta gamma")
    seg.final("alpha beta")
    assert seg.final("games are fun") == "are fun"  # "games" revises the typed "gamma"
    assert seg.uncertain


def test_a_final_that_splits_a_word_carries_the_typed_rest():
    # CodeRabbit: "good" was typed; the first final covers "icecream tastes" only.
    seg = i.Segment(on=True)
    assert typed_ahead(seg, "icecream tastes good") == "icecream tastes good"
    assert seg.final("ice cream tastes") == ""
    assert seg.final("good today") == "today"  # not "good good today"


def test_a_carry_the_next_final_repeats_is_not_typed_twice():
    seg = i.Segment(on=True)
    typed_ahead(seg, "a b c")
    assert seg.final("a b") == ""
    assert seg.final("c d.") == "d."
    assert not seg.uncertain


def test_interims_that_do_not_repeat_the_carry_still_type():
    seg = i.Segment(on=True)
    typed_ahead(seg, "alpha beta gamma")
    seg.final("alpha beta")  # carries "gamma"
    seg.interim("delta epsilon")
    assert seg.interim("delta epsilon zeta") == "delta epsilon"
    assert seg.uncertain
    assert seg.final("delta epsilon zeta") == "zeta"


def test_interims_that_repeat_the_carry_type_only_what_follows():
    seg = i.Segment(on=True)
    typed_ahead(seg, "a b c")
    seg.final("a b")
    seg.interim("c d")
    assert seg.interim("c d e") == "d"
    assert seg.final("c d e.") == "e."
    assert not seg.uncertain


def test_a_final_before_typing_was_decided_then_interims_type_nothing_twice():
    seg = i.Segment()  # off: the route is not decided yet
    seg.interim("one two")
    assert seg.final("one two.") == "one two."
    seg.on = True
    seg.interim("three four")
    assert seg.interim("three four five") == "three four"
    assert seg.catch_up() == ""
    assert seg.final("three four five.") == "five."
