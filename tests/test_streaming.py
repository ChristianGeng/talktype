import random

from talktype.streaming import (
    ALIGN_MAX_STATES,
    _span_ends,
    aligned_rest,
    final_pass,
    final_remainder,
    remainder,
    sentence_cut,
    shares_words,
    stable_prefix,
    tail,
)


def test_stable_prefix_holds_back_last_word():
    assert stable_prefix("hello world".split(), "hello world".split()) == ["hello"]


def test_stable_prefix_stops_at_disagreement():
    prev = "the quick brown fax".split()
    cur = "the quick brown fox jumps".split()
    assert stable_prefix(prev, cur) == ["the", "quick", "brown"]


def test_stable_prefix_ignores_case_and_punctuation():
    assert stable_prefix(["Hello,", "there"], ["hello", "there", "friend"]) == [
        "hello",
        "there",
    ]


def test_stable_prefix_first_pass_types_nothing():
    assert stable_prefix([], "hello there".split()) == []


def test_remainder_simple_continuation():
    assert remainder(["a", "b"], ["a", "b", "c", "d"]) == ["c", "d"]


def test_remainder_after_revised_typed_word():
    typed = "I want to by".split()
    transcript = "I want to buy some milk".split()
    assert remainder(typed, transcript) == ["some", "milk"]


def test_remainder_nothing_new():
    assert remainder(["a", "b"], ["a", "b"]) == []


def test_remainder_empty_typed():
    assert remainder([], ["x"]) == ["x"]


def test_sentence_cut_after_last_sentence_end():
    words = "Hey, I placed an order. My plans changed. So I".split()
    assert sentence_cut(words) == 8


def test_sentence_cut_none():
    assert sentence_cut("no sentence end here,".split()) == 0
    assert sentence_cut([]) == 0


def test_sentence_cut_question_and_quote():
    assert sentence_cut(['Is', 'it', 'done?"', 'Yes']) == 3


def test_tail_is_the_pass_beyond_the_written_words():
    assert tail(["hello", "world"], "hello world how are".split()) == ["how", "are"]


def test_tail_is_the_whole_pass_before_anything_is_written():
    assert tail([], "hello world".split()) == ["hello", "world"]


def test_tail_is_empty_when_the_pass_adds_nothing():
    assert tail(["hello", "world"], ["Hello,", "world"]) == []
    assert tail([], []) == []


def test_tail_follows_a_revised_written_word():
    written = "I want to by".split()
    assert tail(written, "I want to buy some milk".split()) == ["some", "milk"]


def test_tail_is_rewritten_by_the_next_pass():
    written = ["the", "quick"]
    assert tail(written, "the quick brown fax".split()) == ["brown", "fax"]
    assert tail(written, "the quick brown fox jumps".split()) == ["brown", "fox", "jumps"]


def test_final_pass_starts_at_the_offset_for_whisper_and_parakeet():
    for engine in ("whisper", "parakeet"):
        assert final_pass(engine, 48000, ["Hi.", "How"], ["How"]) == (48000, ["How"])


def test_final_pass_without_an_offset_takes_everything():
    for engine in ("whisper", "parakeet"):
        assert final_pass(engine, 0, ["Hi", "there"], ["Hi", "there"]) == (0, ["Hi", "there"])


def test_final_pass_without_streaming_takes_everything():
    assert final_pass("whisper", 0, [], []) == (0, [])


def test_final_pass_of_other_engines_takes_everything():
    for engine in ("nemotron", "api"):
        assert final_pass(engine, 48000, ["Hi.", "How"], ["How"]) == (0, ["Hi.", "How"])


def test_final_remainder_keeps_a_transcript_without_typed_words():
    assert final_remainder(["How"], ["are", "you", "today?"]) == ["are", "you", "today?"]


def test_final_remainder_aligns_like_remainder():
    for typed, transcript in (
        (["How"], ["How", "are", "you?"]),
        (["How", "is"], ["How", "are", "you?"]),
        ([], ["How", "are"]),
    ):
        assert final_remainder(typed, transcript) == remainder(typed, transcript)


def test_shares_words_ignores_case_and_punctuation():
    assert shares_words(["How"], ["how", "thank", "you."])
    assert not shares_words(["How"], ["Thank", "you."])
    assert not shares_words([], ["Thank", "you."])
# Pause: decoded audio without words (#93).


def test_a_pause_is_a_second_of_audio_without_words():
    from talktype.streaming import Pause

    pause = Pause(1.0)
    assert not pause.heard(0.56, words=True)
    assert not pause.heard(0.56, words=False)
    assert pause.heard(0.56, words=False)  # 1.12 s without words
    assert pause.heard(0.56, words=False)  # and still


def test_words_start_the_pause_again():
    from talktype.streaming import Pause

    pause = Pause(1.0)
    assert not pause.heard(0.9, words=False)
    assert not pause.heard(0.1, words=True)
    assert not pause.heard(0.9, words=False)
    assert pause.heard(0.1, words=False)


def test_the_pause_counts_audio_not_calls():
    # A slow decode of 1.2 s of audio at once is as much pause as many
    # small ones; many tiny chunks are not.
    from talktype.streaming import Pause

    assert Pause(1.0).heard(1.2, words=False)
    pause = Pause(1.0)
    assert not any(pause.heard(0.01, words=False) for _ in range(99))
    assert pause.heard(0.01, words=False)


def test_a_slow_decode_with_words_is_no_pause():
    # Devin Review on #94: words in the decoded audio, however late they
    # arrive, mean speech went on.
    from talktype.streaming import Pause

    pause = Pause(1.0)
    pause.heard(0.8, words=False)
    assert not pause.heard(0.56, words=True)
    assert pause.quiet == 0.0


# Found by mutation testing (#107): each test kills a mutant that survived.


def test_normalize_keeps_sharp_s():
    # lower(), not upper(): upper() would fold ß to SS, so "Straße" and
    # "STRASSE" would count as the same word.
    from talktype.streaming import normalize

    assert normalize('"Straße,"') == "straße"
    assert normalize("STRASSE") != normalize("Straße")


def test_sentence_cut_looks_at_the_last_and_the_first_word():
    # The loop runs over every index: the last word and the first.
    assert sentence_cut(["Hello", "world."]) == 2
    assert sentence_cut(["Done.", "and", "then"]) == 1


def test_remainder_after_an_inserted_and_a_revised_word():
    # Whisper inserted "x" and "y" and changed nothing typed: the prefix
    # check fails, and only the alignment finds where typing goes on.
    typed = ["a", "b", "c"]
    assert remainder(typed, ["a", "x", "y", "c", "d"]) == ["d"]


def test_remainder_of_a_long_transcript_aligns_on_frequent_words():
    # autojunk=False: from 200 words on, difflib would treat a word as
    # common as "the" as junk, so the last match would end before it and
    # "rock" would be typed twice.
    words = []
    for i in range(100):
        words += ["the", f"w{i}"]
    typed = words + ["the", "rok"]
    transcript = words + ["uh", "the", "rock", "rolled"]
    assert remainder(typed, transcript) == ["rolled"]


def test_final_pass_offset_boundaries():
    # Offset 0 is "no offset", even for Whisper; 1 sample is an offset.
    assert final_pass("whisper", 0, ["Hi.", "How"], ["How"]) == (0, ["Hi.", "How"])
    assert final_pass("whisper", 1, ["Hi.", "How"], ["How"]) == (1, ["How"])


def test_aligned_rest_finds_typed_words_after_a_repeated_phrase():
    # Devin Review on #237: the first "go to the" must not hide the match.
    typed = "go to the shop and then go to the park".split()
    transcript = "go to the shop and then go to the park today".split()
    assert aligned_rest(typed, transcript) == ["today"]


def test_aligned_rest_refuses_a_phrase_stitched_across_sentences():
    # Devin Review on #237: untyped speech started at "now.".
    typed = "I need to go".split()
    transcript = "Need to go now. I need some time to think. Please go home.".split()
    assert aligned_rest(typed, transcript) is None
    # Even without the later "go", the stitched span is not tight.
    assert aligned_rest(typed, "Need now. I need some time to think. Go on.".split()) is None


def test_aligned_rest_takes_a_missing_first_typed_word():
    assert aligned_rest("I need to go".split(), "Need to go now".split()) == ["now"]


def test_aligned_rest_tolerates_one_word_differing_in_a_long_phrase():
    # "22" typed, "twenty two" heard: two skipped words and one unmatched
    # typed word fit the budget of ten typed words.
    typed = "I need 22 apples and some pears for the big party".split()
    transcript = "I need twenty two apples and some pears for the big party tonight".split()
    assert aligned_rest(typed, transcript) == ["tonight"]
    # A short phrase has no such room.
    assert aligned_rest("I need 22".split(), "I need twenty two".split()) is None


def test_aligned_rest_allows_sentence_ends_on_matched_words():
    typed = "Hello there. How are you".split()
    assert aligned_rest(typed, "Hello there. How are you doing".split()) == ["doing"]


def test_aligned_rest_refuses_a_cut_that_could_fall_at_two_places():
    assert aligned_rest(["go"], "go go home".split()) is None


def test_aligned_rest_refuses_digits_against_words():
    assert aligned_rest("I need 22".split(), "I need twenty two for tomorrow".split()) is None
    assert aligned_rest(["a", "b"], ["a", "b", "c"]) == ["c"]
    assert aligned_rest([], ["x"]) == ["x"]


def test_aligned_rest_of_a_long_dictation_stays_under_the_state_cap():
    # Devin Review on #237: a few minutes of agreeing text visited millions
    # of states. No timing: the count of states expanded is the bound.
    typed = [f"w{i}" for i in range(420)]
    transcript = typed + "and six more words here".split()
    ends, expanded = _span_ends(typed, transcript, transcript, max(1, len(typed) // 5))
    assert ends == {419}
    assert expanded < ALIGN_MAX_STATES // 10
    assert aligned_rest(typed, transcript) == "and six more words here".split()


def test_aligned_rest_of_a_long_dictation_with_repeated_words():
    rng = random.Random(1)
    typed = [f"w{rng.randrange(300)}" for _ in range(420)]
    transcript = typed + ["tail"]
    ends, expanded = _span_ends(typed, transcript, transcript, 84)
    assert ends == {419} and expanded < ALIGN_MAX_STATES
    assert aligned_rest(typed, transcript) == ["tail"]


def test_aligned_rest_gives_up_at_the_state_cap():
    typed = ["the"] * 400
    transcript = typed + ["x"]
    ends, expanded = _span_ends(typed, transcript, transcript, 80, limit=50)
    assert ends is None and expanded <= 50
    assert aligned_rest(typed, transcript) is None


def test_aligned_rest_stops_at_a_second_end():
    ends, _ = _span_ends(["go"], ["go", "go"], ["go", "go"], 1)
    assert ends == {0, 1}
