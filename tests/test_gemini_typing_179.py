"""Typing Gemini's interim words (#179): an agreed last word is typed, a
final that contradicts the typed words is aligned instead of stopping the
turn, and the words heard before the route was decided are typed at once.
No network."""

from talktype import gemini as g
from talktype import streaming


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


GENERATION_COMPLETE = {"serverContent": {"generationComplete": True}}


def typing(**kwargs):
    return g.Transcript(type_interim=True, **kwargs)


def typed_from(tr, *texts):
    return "".join(tr.handle(interim(text)) for text in texts)


# --- 1. the last word two interims agree on is typed ---


def test_an_agreed_last_word_is_typed():
    tr = typing()
    assert tr.handle(interim("front")) == ""  # one interim agrees with nothing
    assert tr.handle(interim("front")) == " front"  # two do, the last word too
    assert tr.handle(interim("front left")) == ""
    assert tr.handle(interim("front left")) == " left"


def test_a_word_still_growing_is_not_typed():
    tr = typing()
    assert typed_from(tr, "speech dis", "speech dispatcher") == " speech"


def test_streaming_stable_prefix_still_holds_the_last_word_back():
    assert streaming.stable_prefix(["a", "b"], ["a", "b"]) == ["a"]


def test_agreed_compares_without_case_and_punctuation():
    assert g.agreed(["Hello,", "world"], ["hello", "world."]) == ["hello", "world."]
    assert g.agreed([], ["a"]) == []


# --- 2. a contradicting final is aligned, no words lost ---


def contradicted(typed_words: str, final_text: str, **kwargs):
    tr = typing(**kwargs)
    typed_from(tr, typed_words, typed_words)
    assert tr.turn_words == typed_words.split()
    return tr, tr.handle(final(final_text))


def test_a_final_that_splits_a_typed_word_writes_its_later_words():
    tr, out = contradicted("Probier einzugeben und", "Probier einzu geben und schau")
    assert out == " schau" and tr.uncertain


def test_a_final_that_joins_two_typed_words_writes_its_later_words():
    tr, out = contradicted("in Google Docs", "in GoogleDocs kommt")
    assert out == " kommt" and tr.uncertain


def test_a_final_that_changes_a_word_writes_its_later_words():
    tr, out = contradicted("a b c", "a x c d")
    assert out == " d" and tr.uncertain


def test_a_final_that_changes_the_last_typed_word_writes_its_later_words():
    tr, out = contradicted("a b c", "a b x d")
    assert out == " d" and tr.uncertain


def test_the_turn_goes_on_after_an_aligned_final():
    tr, out = contradicted("a bc", "a b c")
    assert out == "" and tr.uncertain
    assert tr.handle(final("d")) == " d"  # a later final of the turn
    assert tr.handle(GENERATION_COMPLETE) == ""
    assert tr.handle(final("e")) == " e"  # and the next turn


def test_the_alignment_logs_counts_only():
    lines = []
    tr, out = contradicted(
        "Probier einzugeben und", "Probier einzu geben und schau", log=lines.append
    )
    assert out == " schau"
    assert len(lines) == 1
    assert not any(w in lines[0] for w in ("Probier", "einzugeben", "schau", "geben"))
    assert any(c.isdigit() for c in lines[0])


def test_the_live_case_of_2026_12_12_loses_no_word():
    # 12 words typed, a final of 13 (one typed word split in two).
    words = "Probier das jetzt mal hier einzugeben und schau was in Google kommt."
    tr, out = contradicted(words, words.replace("einzugeben", "einzu geben") + " Genau")
    assert out == " Genau"


# --- 3. the words heard before the route was decided are typed at once ---


def test_catch_up_types_what_the_last_two_interims_agree_on():
    tr = g.Transcript()  # the route is not decided yet: nothing typed
    assert typed_from(tr, "a b", "a b c", "a b c") == ""
    tr.type_interim = True
    assert tr.catch_up() == [(" a b c", False)]
    assert tr.catch_up() == []  # once
    assert tr.handle(interim("a b c d")) == ""
    assert tr.handle(interim("a b c d")) == " d"


def test_catch_up_after_one_interim_types_nothing():
    tr = g.Transcript()
    tr.handle(interim("a b"))
    tr.type_interim = True
    assert tr.catch_up() == []


def test_catch_up_without_typing_or_after_a_failure_types_nothing():
    tr = g.Transcript()
    typed_from(tr, "a", "a")
    assert tr.catch_up() == []
    tr.type_interim, tr.failed = True, True
    assert tr.catch_up() == []


# --- review of #180: the alignment's rules ---


def test_an_exact_split_or_join_boundary_wins_over_the_last_word():
    # CodeRabbit: "in GoogleDocs" covers the typed "in Google Docs" exactly;
    # the second "Docs" is a new word, not the typed one.
    assert g.aligned("in Google Docs".split(), "in GoogleDocs Docs now".split()) == 2
    tr, out = contradicted("in Google Docs", "in GoogleDocs Docs now")
    assert out == " Docs now"


def test_a_changed_word_of_another_length_skips_no_new_word():
    # CodeRabbit: "configuration" heard as "settings": one word for one.
    tr, out = contradicted("open configuration", "open settings now please")
    assert out == " now please"


def test_a_short_contradicting_final_is_not_lost_at_the_turn_end():
    # CodeRabbit: fewer letters than typed, but a word more.
    tr, out = contradicted("open configuration", "open settings now")
    assert out + tr.handle(GENERATION_COMPLETE) == " now"


def test_a_final_with_fewer_words_than_typed_waits_for_the_next():
    tr, out = contradicted("a b c d", "a x")
    assert out == ""
    assert tr.handle(final("c d e")) == " e"  # no "c d" twice


def test_repeated_words_are_aligned_to_the_typed_count():
    # Claude: repeated short words must neither skip nor repeat one.
    assert g.aligned(["a", "x", "the"], ["a", "the", "the", "cat"]) == 3
    tr, out = contradicted("a x the", "a the the cat")
    assert out == " cat"


def test_interim_words_after_an_aligned_final_are_written_at_the_turn_end():
    # Claude: after an alignment the turn's interim follows the typed words,
    # not the final's; its words after them are not lost.
    tr, out = contradicted("a b", "a x")
    assert out == "" and tr.uncertain
    tr.handle(interim("a b c"))
    assert tr.handle(GENERATION_COMPLETE) == " c"
