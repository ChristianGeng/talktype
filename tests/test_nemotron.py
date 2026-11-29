from talktype.nemotron import AUTO, lang_id, strip_tags


def test_lang_id_plain_and_regional_codes():
    assert lang_id("en") == 0
    assert lang_id("de") == 9
    assert lang_id("de-DE") == 9
    assert lang_id("EN-gb") == 0


def test_lang_id_unknown_or_missing_is_auto_detect():
    assert lang_id(None) == AUTO
    assert lang_id("") == AUTO
    assert lang_id("xx") == AUTO


def test_strip_tags_removes_language_tag_and_its_space():
    assert strip_tags("I placed. <en-US> My work") == "I placed. My work"
    assert strip_tags(" <de-DE>Hallo") == "Hallo"


def test_strip_tags_leaves_other_angle_brackets():
    assert strip_tags("use <b> here") == "use <b> here"
def test_buffered_is_the_audio_not_decoded_yet():
    # The rest of a feed shorter than a chunk waits for the next (#93).
    import numpy as np

    from talktype.nemotron import Stream

    stream = Stream.__new__(Stream)  # no model: decoding is stubbed
    stream.chunk = 4
    stream._pending = np.zeros(0, dtype=np.float32)
    stream._run = lambda chunk: "x"
    assert stream.buffered == 0
    assert stream.feed(np.zeros(6)) == "x"
    assert stream.buffered == 2
    assert stream.feed(np.zeros(2)) == "x"
    assert stream.buffered == 0
