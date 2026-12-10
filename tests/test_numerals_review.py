"""Review fixes on #165: text2num's minimum, pt-PT's long scale, scale words
cut between pieces, and every example streamed piece by piece."""

from pathlib import Path

import pytest

from talktype import numerals

from tests.test_numerals import EN, OTHER

ROOT = Path(__file__).resolve().parent.parent


def test_minimum_text2num_converts_every_language():
    # text2num 2.5.2 rejects it and nl ("Language not supported"); 3.0.0 is
    # the lowest release that converts all of LANGUAGES.
    for name in ("pyproject.toml", "requirements.txt"):
        assert "text2num>=3.0.0" in (ROOT / name).read_text(encoding="utf-8")
    for language in numerals.LANGUAGES:
        assert numerals.Numerals(language), language


def test_a_language_text2num_rejects_stays_words_and_is_said_once(monkeypatch, capsys):
    real = numerals.alpha2digit

    def old_text2num(text, language, *args, **kwargs):
        if language == "it":
            raise Exception("Language not supported")
        return real(text, language, *args, **kwargs)

    monkeypatch.setattr(numerals, "alpha2digit", old_text2num)
    monkeypatch.setattr(numerals, "_WARNED", set())
    first = numerals.Numerals("it")
    assert not first
    assert first.apply("buongiorno trentadue") == "buongiorno trentadue"
    stream = first.stream()
    assert stream.feed("buongiorno ", word_end=True) == "buongiorno "
    assert stream.flush() == ""
    numerals.Numerals("it-IT")
    err = capsys.readouterr().err
    assert err.count("does not convert it") == 1
    assert numerals.Numerals("fr")  # the others are unaffected


PT_LONG = [
    "dois biliões de euros",
    "um bilião",
    "três triliões e quatrocentos milhões de euros",
    "dois milhões e três biliões",
    "custa dois biliões.",
]


@pytest.mark.parametrize("language", ["pt-PT", "pt_PT", "PT-pt"])
@pytest.mark.parametrize("sentence", PT_LONG)
def test_portuguese_of_portugal_leaves_long_scale_numbers_as_spoken(language, sentence):
    # text2num would write "bilião" as 10^9; in Portugal it is 10^12.
    assert numerals.Numerals(language).apply(sentence) == sentence


def test_portuguese_of_portugal_still_converts_the_rest():
    n = numerals.Numerals("pt-PT")
    assert n.apply("trinta e dois livros e dois biliões de euros") == (
        "32 livros e dois biliões de euros"
    )
    assert n.apply("dois biliões de euros e vinte e três livros") == (
        "dois biliões de euros e 23 livros"
    )
    assert n.apply("dois milhões") == "2000000"


@pytest.mark.parametrize("language", ["pt", "pt-BR", "pt_BR"])
def test_brazilian_billions_are_converted(language):
    n = numerals.Numerals(language)
    assert n.apply("dois bilhões de reais") == "2000000000 de reais"
    assert n.apply("um bilhão") == "1000000000"


def every_piece_split(n, sentence):
    """Streamed in two pieces at every cut, and word by word, equals apply()."""
    whole = n.apply(sentence)
    for i in range(len(sentence) + 1):
        stream = n.stream()
        out = stream.feed(sentence[:i]) + stream.feed(sentence[i:]) + stream.flush()
        assert out == whole, (sentence[:i], sentence[i:])
        # A cut after a whole word, said so.
        if sentence[:i].endswith(" ") or i == len(sentence):
            stream = n.stream()
            out = stream.feed(sentence[:i], True) + stream.feed(sentence[i:]) + stream.flush()
            assert out == whole, (sentence[:i], sentence[i:], "word_end")
    stream = n.stream()
    out = "".join(stream.feed(" " + w, word_end=True) for w in sentence.split())
    assert (out + stream.flush()).strip() == whole


@pytest.mark.parametrize("sentence", PT_LONG + ["trinta e dois e dois biliões de euros e três"])
def test_portuguese_of_portugal_long_scale_streams_like_the_whole(sentence):
    every_piece_split(numerals.Numerals("pt-PT"), sentence)


def test_punctuation_after_a_long_scale_number_does_not_split_it():
    n = numerals.Numerals("pt-PT")
    sentence = "O valor é um bilião e duzentos milhões."
    assert n.apply(sentence) == sentence
    every_piece_split(n, sentence)


@pytest.mark.parametrize("mark", [".", ",", "?", "!", ";"])
def test_punctuation_ends_a_long_scale_number(mark):
    n = numerals.Numerals("pt-PT")
    sentence = f"Foram dois biliões{mark} Trinta pessoas vieram{mark}"
    assert n.apply(sentence) == f"Foram dois biliões{mark} 30 pessoas vieram{mark}"
    every_piece_split(n, sentence)


def test_punctuation_before_a_long_scale_number_ends_the_run():
    n = numerals.Numerals("pt-PT")
    sentence = "Vieram trinta, dois biliões de euros."
    assert n.apply(sentence) == "Vieram 30, dois biliões de euros."
    every_piece_split(n, sentence)


# Scale words that are numbers only with their neighbours: "due milioni"
# alone is no number for text2num, so a piece ending there was written
# before "trecentomila" came ("2000000 300000 euro").
SCALES = {
    "it": [
        "due milioni trecentomila euro",
        "un miliardo e due milioni di euro",
        "due miliardi e tre milioni di euro",
        "un milione duecentomila euro",
    ],
    "fr": ["deux millions trois cent mille euros", "trois milliards deux millions d'euros"],
    "es": ["dos millones trescientos mil euros", "tres mil millones y dos millones de euros"],
    "pt": ["dois milhões trezentos mil euros", "três bilhões e dois milhões de reais"],
    "nl": ["twee miljoen driehonderdduizend euro", "drie miljard en twee miljoen euro"],
    "de": ["zwei Millionen dreihunderttausend Euro", "drei Milliarden zwei Millionen Euro"],
    "en": ["two million three hundred thousand euros"],
}
SCALE_CASES = [(lang, s) for lang, ss in SCALES.items() for s in ss]


@pytest.mark.parametrize("language, sentence", SCALE_CASES)
def test_scale_words_whole_words_then_cuts_anywhere_give_the_whole(language, sentence):
    every_piece_split(numerals.Numerals(language), sentence)


def test_italian_due_milioni_then_trecentomila():
    stream = numerals.Numerals("it").stream()
    out = stream.feed("due milioni", word_end=True)
    out += stream.feed(" trecentomila euro", word_end=True) + stream.flush()
    assert out == "2300000 euro"


def test_a_lone_english_ordinal_is_held_on_purpose():
    # "twenty" + "first" is 21st: a spoken ordinal waits for the next piece
    # like a number word, in every language (Numerals._is_held).
    stream = EN.stream()
    assert stream.feed("the first", word_end=True) == "the"
    assert stream.holding
    assert stream.feed(" run", word_end=True) == " first run"  # alone it stays a word
    stream = EN.stream()
    assert stream.feed("the twentieth", word_end=True) == "the"
    assert stream.flush() == " 20th"


README_EXAMPLES = {
    "en": ["ninety nine", "three point five", "twenty first"],
    "de": ["neunundneunzig"],
    "es": ["treinta y dos"],
    "fr": ["quatre-vingt-dix-neuf"],
}


def test_the_readme_examples_are_in_the_readme():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for phrases in README_EXAMPLES.values():
        for phrase in phrases:
            assert phrase in readme, phrase


PROPERTY_CASES = (
    [
        (lang, "say " + phrase + " now")
        for lang, phrases in README_EXAMPLES.items()
        for phrase in phrases
    ]
    + [
        (lang, spoken + " and " + spoken)
        for lang, cases in OTHER.items()
        for spoken, _ in cases
    ]
    + SCALE_CASES
)


@pytest.mark.parametrize("language, sentence", PROPERTY_CASES)
def test_every_example_streamed_piece_by_piece_equals_apply(language, sentence):
    every_piece_split(numerals.Numerals(language), sentence)
