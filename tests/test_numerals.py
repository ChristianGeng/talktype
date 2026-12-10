"""Spoken numbers as digits (#70), whole and streamed."""

import pytest

from talktype import numerals
from talktype import replacements

EN = numerals.Numerals("en")


@pytest.mark.parametrize(
    "spoken, written",
    [
        ("we need ninety nine samples", "we need 99 samples"),
        ("version three point five", "version 3.5"),
        ("the twenty first run", "the 21st run"),
        ("about one thousand two hundred and thirty four files", "about 1234 files"),
        ("Ninety nine bottles.", "99 bottles."),
        ("twenty-one pilots", "21 pilots"),
        # Small isolated numbers stay words in running text.
        ("one of the models", "one of the models"),
        ("it took two hours", "it took two hours"),
    ],
)
def test_english(spoken, written):
    assert EN.apply(spoken) == written


@pytest.mark.parametrize(
    "spoken, written",
    [
        ("wir brauchen neunundneunzig Beispiele", "wir brauchen 99 Beispiele"),
        ("zweihundertdreiundvierzig Dateien", "243 Dateien"),
        ("eins von den Modellen", "eins von den Modellen"),
    ],
)
def test_german(spoken, written):
    assert numerals.Numerals("de").apply(spoken) == written


@pytest.mark.parametrize("language", [None, "", "ja", "xx", "da", "ru"])
def test_unknown_or_unset_language_leaves_text_alone(language):
    off = numerals.Numerals(language)
    assert not off
    assert off.apply("ninety nine") == "ninety nine"
    assert off.stream().feed("ninety") == "ninety"


def test_disabled_leaves_text_alone():
    assert numerals.Numerals("en", enabled=False).apply("ninety nine") == "ninety nine"


@pytest.mark.parametrize("language", ["en-US", "EN", "de_DE"])
def test_language_variants_count(language):
    assert numerals.Numerals(language)


@pytest.mark.parametrize(
    "text, held",
    [
        ("we need ninety", " ninety"),
        ("we need ninety nine", " ninety nine"),
        ("a hundred and", " hundred and"),
        ("three point", "three point"),
        ("we need ninety nine samples", ""),
        ("cats and", ""),  # a connector without a number before it
        ("ninety nine.", ""),  # punctuation ends the number
    ],
)
def test_what_the_end_of_a_whole_word_piece_holds(text, held):
    assert text[EN.hold_from(text, word_end=True) :] == held


@pytest.mark.parametrize(
    "text, held",
    [
        ("we need fo", " fo"),  # may become "forty"
        ("seven", "seven"),  # may become "seventeen"
        ("There's a dupli", ""),  # cannot become a number
        ("we got twenty fir", " twenty fir"),  # may become "twenty first"
        ("the", ""),
    ],
)
def test_a_cut_off_last_word_is_held_if_it_may_become_a_number(text, held):
    assert text[EN.hold_from(text) :] == held


def test_german_compounds_cut_off_are_held():
    de = numerals.Numerals("de")
    assert de.may_continue("neunund")
    assert de.may_continue("zweihundertdrei")
    assert not de.may_continue("Beisp")


SENTENCES = [
    "we need ninety nine samples and the one thing costs three point five euros.",
    "About one thousand two hundred and thirty four files, then twenty first place.",
    "It took two hours and forty five minutes for seventeen runs",
]


@pytest.mark.parametrize("sentence", SENTENCES)
def test_every_split_into_two_pieces_gives_the_whole_text(sentence):
    whole = EN.apply(sentence)
    for i in range(len(sentence) + 1):
        stream = EN.stream()
        out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
        assert out == whole, (i, sentence[:i], sentence[i:])


@pytest.mark.parametrize("sentence", SENTENCES)
def test_word_by_word_with_word_ends_gives_the_whole_text(sentence):
    # How the Whisper and Parakeet sessions feed: whole words, word_end=True.
    stream = EN.stream()
    out = "".join(stream.feed(" " + word, word_end=True) for word in sentence.split())
    out += stream.flush()
    assert out.strip() == EN.apply(sentence)


def test_pieces_come_out_as_soon_as_no_number_can_follow():
    stream = EN.stream()
    assert stream.feed("we need ninety") == "we need"
    assert stream.holding
    assert stream.feed(" nine") == ""
    assert stream.feed(" samples") == " 99 samples"
    assert not stream.holding


def test_preview_shows_held_numbers_without_changing_the_stream():
    stream = EN.stream()
    stream.feed("we need ninety")
    assert stream.preview(" nine samples") == " 99 samples"
    assert stream.feed(" nine samples", word_end=True) == " 99 samples"


def test_chain_converts_numbers_before_replacements():
    replacer = replacements.Replacer({"onyx": "onnx", "gpt 4": "GPT-4"})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    pieces = ["we need ninety", " nine onyx", " models and gpt", " four"]
    out = "".join(chain.feed(p) for p in pieces) + chain.flush()
    assert out == "we need 99 onnx models and GPT-4"


@pytest.mark.parametrize(
    "sentence", SENTENCES + ["the onyx model needs ninety nine runs of cloud code"]
)
def test_chain_over_every_split_equals_whole_text(sentence):
    replacer = replacements.Replacer({"onyx": "onnx", "cloud code": "Claude Code"})
    whole = replacer.apply(EN.apply(sentence))
    for i in range(len(sentence) + 1):
        chain = numerals.Chain(EN.stream(), replacer.stream())
        out = chain.feed(sentence[:i]) + chain.feed(sentence[i:]) + chain.flush()
        assert out == whole, (i, sentence[:i], sentence[i:])


def test_chain_preview():
    replacer = replacements.Replacer({"onyx": "onnx"})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    chain.feed("we need ninety")
    assert chain.preview(" nine onyx") == " 99 onnx"


def test_every_split_into_three_pieces_gives_the_whole_text():
    sentence = "costs three point five and a hundred and five, not twenty one"
    whole = EN.apply(sentence)
    for i in range(len(sentence) + 1):
        for j in range(i, len(sentence) + 1):
            stream = EN.stream()
            pieces = (sentence[:i], sentence[i:j], sentence[j:])
            out = "".join(stream.feed(p) for p in pieces) + stream.flush()
            assert out == whole, pieces


def test_german_every_split_gives_the_whole_text():
    de = numerals.Numerals("de")
    sentence = "wir brauchen neunundneunzig Beispiele und zweihundertdrei Dateien"
    whole = de.apply(sentence)
    for i in range(len(sentence) + 1):
        stream = de.stream()
        out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
        assert out == whole, (sentence[:i], sentence[i:])

def test_only_languages_with_both_word_lists_are_converted():
    # "treinta y dos" would stream as "30 y dos" without Spanish connectors
    # (Devin Review on #73): only languages with both lists are converted.
    assert numerals.LANGUAGES == ("en", "de", "fr", "es", "pt", "it", "nl")
    assert set(numerals.ATOMS) == set(numerals.LANGUAGES)
    assert numerals.Numerals("da").apply("treogtredive") == "treogtredive"


# More languages (#76): whole texts, then every split.

OTHER = {
    "fr": [
        ("quatre-vingt-dix-neuf", "99"),
        ("vingt et un", "21"),
        ("mille deux cent trente-quatre", "1234"),
        ("trois virgule cinq", "3,5"),
        ("il y a quatre-vingt-dix-neuf bouteilles", "il y a 99 bouteilles"),
    ],
    "es": [
        ("treinta y dos", "32"),
        ("ciento veintitrés", "123"),
        ("tres coma cinco", "3,5"),
        ("hay cuarenta y cinco libros", "hay 45 libros"),
    ],
    "pt": [
        ("trinta e dois", "32"),
        ("cento e vinte e três", "123"),
        ("três vírgula cinco", "3,5"),
        ("temos quarenta e cinco livros", "temos 45 livros"),
    ],
    "it": [
        ("trentadue", "32"),
        ("trentotto", "38"),
        ("centottanta", "180"),
        ("tre virgola cinque", "3,5"),
        ("abbiamo quarantacinque libri", "abbiamo 45 libri"),
    ],
    "nl": [
        ("negenennegentig", "99"),
        ("tweeëntwintig", "22"),
        ("honderd en vijf", "105"),
        ("drie komma vijf", "3,5"),
        ("we hebben vijfenveertig boeken", "we hebben 45 boeken"),
    ],
}

PAIRS = [(lang, s, w) for lang, cases in OTHER.items() for s, w in cases]


@pytest.mark.parametrize("language, spoken, written", PAIRS)
def test_other_languages_write_digits(language, spoken, written):
    assert numerals.Numerals(language).apply(spoken) == written


def test_dictating_treinta_y_dos_in_spanish_streams_as_32():
    stream = numerals.Numerals("es").stream()
    pieces = ["treinta", " y", " dos", " libros"]
    out = "".join(stream.feed(p, word_end=True) for p in pieces) + stream.flush()
    assert out == "32 libros"
    stream = numerals.Numerals("es").stream()
    out = stream.feed("treinta y") + stream.feed(" dos libros") + stream.flush()
    assert out == "32 libros"


def test_every_language_has_connectors_and_atoms():
    for language in numerals.LANGUAGES:
        assert numerals.CONNECTORS[language]
        assert numerals.ATOMS[language]
        assert numerals.Numerals(language)


def _sentences(language):
    cases = [s for s, _ in OTHER[language]]
    return [" ".join(cases), " und ".join(cases[::-1]), cases[-1] + "."]


@pytest.mark.parametrize("language", list(OTHER))
def test_other_languages_every_split_gives_the_whole_text(language):
    n = numerals.Numerals(language)
    for sentence in _sentences(language):
        whole = n.apply(sentence)
        for i in range(len(sentence) + 1):
            stream = n.stream()
            out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
            assert out == whole, (language, sentence[:i], sentence[i:])


@pytest.mark.parametrize("language", list(OTHER))
def test_other_languages_word_by_word_gives_the_whole_text(language):
    n = numerals.Numerals(language)
    for sentence in _sentences(language):
        stream = n.stream()
        out = "".join(stream.feed(" " + w, word_end=True) for w in sentence.split())
        assert (out + stream.flush()).strip() == n.apply(sentence)


ORDINALS_AND_COMPOUNDS = [
    ("fr", "le vingt et unième jour et le cinquième étage"),
    ("fr", "soixante-dix-sept et quatre-vingt-onze, cent vingt et un virgule cinq"),
    ("es", "el vigésimo primero día y el tercero, veintiún libros y veintiuno"),
    ("es", "ciento cincuenta y tres coma dos y dos mil veinticuatro"),
    ("pt", "o vigésimo primeiro dia e o terceiro, dois mil e vinte e quatro"),
    ("pt", "cento e cinquenta e três vírgula dois"),
    ("it", "il ventesimo giorno e il terzo, duemilaventiquattro anni"),
    ("it", "centocinquantatré virgola due, ventuno libri e ventotto"),
    ("nl", "de eenentwintigste dag en de derde, tweeduizend vierentwintig"),
    ("nl", "honderd drieënvijftig komma twee en eenentwintig boeken"),
]


@pytest.mark.parametrize("language, sentence", ORDINALS_AND_COMPOUNDS)
def test_ordinals_and_long_compounds_split_anywhere(language, sentence):
    n = numerals.Numerals(language)
    whole = n.apply(sentence)
    for i in range(len(sentence) + 1):
        stream = n.stream()
        out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
        assert out == whole, (sentence[:i], sentence[i:])
    stream = n.stream()
    out = "".join(stream.feed(" " + w, word_end=True) for w in sentence.split())
    assert (out + stream.flush()).strip() == whole


def test_two_ordinals_in_a_row_are_one_number():
    # "vigésimo" alone is "20º"; with "primero" it is "21º".
    es = numerals.Numerals("es")
    assert es.apply("el vigésimo primero día") == "el 21º día"
    stream = es.stream()
    assert stream.feed("el vigésimo", word_end=True) == "el"
    assert stream.feed(" primero día", word_end=True) == " 21º día"


@pytest.mark.parametrize("language", list(OTHER))
def test_other_languages_every_split_into_three_pieces(language):
    n = numerals.Numerals(language)
    sentence = " ".join(s for s, _ in OTHER[language][:3])
    whole = n.apply(sentence)
    for i in range(len(sentence) + 1):
        for j in range(i, len(sentence) + 1):
            stream = n.stream()
            pieces = (sentence[:i], sentence[i:j], sentence[j:])
            out = "".join(stream.feed(p) for p in pieces) + stream.flush()
            assert out == whole, (language, pieces)


@pytest.mark.parametrize(
    "language, word",
    [
        ("fr", "quatre-vingt-"),
        ("fr", "quatre-vingt-di"),
        ("es", "trein"),
        ("es", "veinti"),
        ("pt", "trin"),
        ("it", "trent"),
        ("it", "centottan"),
        ("nl", "negenen"),
        ("nl", "tweeën"),
    ],
)
def test_other_languages_compounds_cut_off_are_held(language, word):
    assert numerals.Numerals(language).may_continue(word)


@pytest.mark.parametrize(
    "language, word",
    [("fr", "bouteil"), ("es", "libr"), ("pt", "livr"), ("it", "libr"), ("nl", "boek")],
)
def test_other_languages_cut_off_words_that_are_no_numbers_are_not_held(language, word):
    assert not numerals.Numerals(language).may_continue(word)


@pytest.mark.parametrize(
    "language, connector, number",
    [
        ("fr", "et", "vingt"),
        ("es", "y", "treinta"),
        ("pt", "e", "trinta"),
        ("it", "e", "mille"),
        ("nl", "en", "honderd"),
    ],
)
def test_a_connector_after_a_number_is_held_but_not_without_one(language, connector, number):
    n = numerals.Numerals(language)
    text = f"{number} {connector}"
    assert text[n.hold_from(text, word_end=True) :] == text
    text = f"xyz {connector}"
    assert text[n.hold_from(text, word_end=True) :] == ""


@pytest.mark.parametrize(
    "language, sentence",
    [
        ("en", "it was minus twenty degrees and minus two at night"),
        ("de", "es waren minus zwanzig Grad"),
    ],
)
def test_minus_gives_the_whole_text_however_it_is_split(language, sentence):
    # alpha2digit keeps "minus" as a word ("minus 20"), so writing it before
    # the number arrives changes nothing.
    n = numerals.Numerals(language)
    whole = n.apply(sentence)
    assert "minus 20" in whole
    for i in range(len(sentence) + 1):
        stream = n.stream()
        out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
        assert out == whole, (sentence[:i], sentence[i:])
    stream = n.stream()
    out = "".join(stream.feed(" " + w, word_end=True) for w in sentence.split())
    assert (out + stream.flush()).strip() == whole
# release(): a pause in speech writes the held number (#93).


def test_release_writes_the_held_number_and_the_stream_goes_on():
    stream = EN.stream()
    assert stream.feed("we need two hundred thirty two") == "we need"
    assert stream.holding
    assert stream.release() == " 232"
    assert not stream.holding
    assert stream.feed(" samples", word_end=True) == " samples"
    assert stream.flush() == ""


def test_release_with_nothing_held_returns_nothing():
    stream = EN.stream()
    assert stream.release() == ""
    assert stream.feed("hello world", word_end=True) == "hello world"
    assert stream.release() == ""


def test_release_writes_a_trailing_connector_with_its_number():
    stream = EN.stream()
    assert stream.feed("costs two hundred and") == "costs"
    assert stream.release() == " 200 and"


def test_a_number_continued_after_a_release_comes_out_in_two_parts():
    # The trade-off of writing after a pause: "two hundred", pause, "and
    # five" is not 205.
    stream = EN.stream()
    assert stream.feed("two hundred") == ""
    assert stream.release() == "200"
    out = stream.feed(" and five apples", word_end=True) + stream.flush()
    assert out == " and 5 apples"


@pytest.mark.parametrize(
    "first, rest, written",
    [
        ("it took fo", "rty minutes", " 40 minutes"),  # "fo" of "forty"
        ("costs two hundred a", "nd five apples", " 205 apples"),  # "a" of "and"
    ],
)
def test_release_keeps_a_word_cut_off_between_pieces(first, rest, written):
    # Local Devin review on #94: written now, the word would be split.
    stream = EN.stream()
    stream.feed(first)
    assert stream.release() == ""
    assert stream.holding
    assert stream.feed(rest, word_end=True) + stream.flush() == written


def test_chain_release_keeps_a_cut_off_word_for_the_replacements():
    # "on" may become "one", and is the start of "onyx".
    replacer = replacements.Replacer({"onyx": "onnx"})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    assert chain.feed("we run on") == "we run"
    assert chain.release() == ""
    assert chain.feed("yx models", word_end=True) == " onnx models"



def test_german_release():
    stream = numerals.Numerals("de").stream()
    assert stream.feed("wir brauchen zweihundert") == "wir brauchen"
    assert stream.release() == " 200"


def test_release_on_a_disabled_stream_returns_nothing():
    stream = numerals.Numerals("en", enabled=False).stream()
    assert stream.feed("two hundred") == "two hundred"
    assert stream.release() == ""


@pytest.mark.parametrize("sentence", SENTENCES)
def test_a_release_between_any_two_words_converts_both_parts_on_their_own(sentence):
    # Output with a release after word k == converting words[:k] and
    # words[k:] separately; nothing is lost or repeated.
    words = sentence.split()
    for k in range(len(words) + 1):
        stream = EN.stream()
        out = "".join(stream.feed(" " + w, word_end=True) for w in words[:k])
        out += stream.release()
        out += "".join(stream.feed(" " + w, word_end=True) for w in words[k:])
        out += stream.flush()
        before = EN.apply(" " + " ".join(words[:k])) if k else ""
        after = EN.apply(" " + " ".join(words[k:])) if k < len(words) else ""
        assert out == before + after, k


def test_chain_release_keeps_the_replacements():
    replacer = replacements.Replacer({"gpt 4": "GPT-4"})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    assert chain.feed("we use gpt four") == "we use"
    assert chain.holds_number
    assert chain.release() == " GPT-4"
    assert not chain.holds_number
    assert chain.flush() == ""


def test_chain_release_leaves_a_phrase_the_number_may_begin_waiting():
    replacer = replacements.Replacer({"4 k": "4K"})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    assert chain.feed("a four") == "a"
    assert chain.release() == ""  # "4" may begin "4 k"
    assert chain.feed(" k screen", word_end=True) == " 4K screen"


def test_chain_release_with_nothing_held_returns_nothing():
    chain = numerals.Chain(EN.stream(), replacements.Replacer({}).stream())
    assert not chain.holds_number
    assert chain.release() == ""
    assert chain.feed("hello", word_end=True) == "hello"
    assert chain.release() == ""
@pytest.mark.parametrize(
    "language, word, whole",
    [
        ("en", "ninety", True),
        ("en", "seven", True),
        ("en", "first", True),  # an ordinal: text2num alone rejects it
        ("en", "twenty-first", True),
        ("en", "hundredth", True),
        ("en", "and", True),
        ("en", "fo", False),  # of "forty"
        ("en", "on", False),  # of "one"
        ("en", "a", False),  # of "and"
        ("de", "zwanzig", True),
        ("de", "neunundneunzig", True),
        ("de", "dritte", True),
        ("de", "zwanzigste", True),
        ("de", "und", True),
        ("de", "neunund", False),  # of "neunundneunzig"
        ("de", "te", False),  # only a suffix
    ],
)
def test_whole_number_words_and_cut_off_parts(language, word, whole):
    assert numerals.Numerals(language).is_whole(word) is whole


def test_release_writes_a_spoken_ordinal():
    # Devin Review on #94: "first" is no cardinal, but a whole word.
    stream = EN.stream()
    assert stream.feed("I came twenty first") == "I came"
    assert stream.release() == " 21st"


# Found by mutation testing (#107): each test kills a mutant that survived.


@pytest.mark.parametrize(
    "language, word, may",
    [
        ("en", "twenty-fo", True),  # a hyphenated number goes on after its "-"
        ("en", "twenty-", True),  # nothing after the "-" yet
        ("en", "dupli-fo", False),  # the part before the "-" is no number
        ("en", "sixx", False),  # an atom, then nothing an atom starts with
        (
            "de",
            "dreißigt",
            True,
        ),  # longest atom first: dreißig|t(ausend), not drei|ßigt
    ],
)
def test_may_continue(language, word, may):
    assert numerals.Numerals(language).may_continue(word) is may


def test_a_whole_last_word_that_may_begin_a_number_is_written():
    # word_end reaches hold_from: "on" is a word here, not "one" cut off.
    assert EN.stream().feed("turn on", word_end=True) == "turn on"
    replacer = replacements.Replacer({})
    chain = numerals.Chain(EN.stream(), replacer.stream())
    assert chain.feed("turn on", word_end=True) == "turn on"


def test_preview_without_an_argument_shows_what_is_held():
    stream = EN.stream()
    assert stream.feed("ninety") == ""
    assert stream.preview() == "90"
    chain = numerals.Chain(stream, replacements.Replacer({"90": "ninety"}).stream())
    assert chain.preview() == "ninety"


def test_chain_tells_the_replacements_that_held_numbers_end_a_word():
    # "five" waits in the numbers, so "on" is a whole word: no "onyx" can
    # come of it, and the replacements write it now.
    chain = numerals.Chain(
        EN.stream(), replacements.Replacer({"onyx": "ONNX"}).stream()
    )
    assert chain.feed("on five") == "on"


def test_chain_release_without_a_held_number_leaves_the_replacements_waiting():
    # Nothing held in the numbers: the replacements keep "ony", which the
    # next piece makes "onyx", instead of writing it at the pause.
    chain = numerals.Chain(
        EN.stream(), replacements.Replacer({"onyx": "ONNX"}).stream()
    )
    assert chain.feed("ony") == ""
    assert chain.release() == ""
    assert chain.feed("x") + chain.flush() == "ONNX"
