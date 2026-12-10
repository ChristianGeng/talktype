"""The README's comparison table is made from capabilities.ENTRIES (#140)."""

import dataclasses

import pytest

from talktype import capabilities, comparison, engines, nemotron


def rows():
    """The table's rows as lists of cells, by engine label."""
    lines = comparison.table().splitlines()
    body = [line for line in lines[2:] if line.startswith("| ")]
    return {
        cells[0]: cells for cells in (line.strip("| ").split(" | ") for line in body)
    }


def cell(label, column):
    return rows()[label][comparison.COLUMNS.index(column)]


def test_one_row_per_entry_in_order_with_every_column():
    table = rows()
    assert list(table) == [e.label for e in capabilities.ENTRIES.values()]
    assert all(len(cells) == len(comparison.COLUMNS) for cells in table.values())


def test_the_price_column_names_the_price_date():
    assert f"USD per minute ({capabilities.PRICE_DATE})" in comparison.table()


def test_every_api_entry_has_a_url_that_names_it():
    apis = {n for n in capabilities.ENTRIES if n not in engines.ENGINE_EXTRA}
    assert set(comparison.API_URLS) == apis
    for name, url in comparison.API_URLS.items():
        assert capabilities.api_provider(url) == name, url


def test_chosen_by():
    assert (
        cell("Whisper", "Chosen by") == "`stream_engine` or `final_engine`: `whisper`"
    )
    assert cell("Deepgram Nova-3", "Chosen by") == "`stream_engine: deepgram-realtime`"
    assert cell("OpenAI API", "Chosen by") == "`api_url` at api.openai.com"
    assert "another OpenAI-compatible API" in cell("OpenAI-compatible API", "Chosen by")


def test_output_and_audio():
    assert cell("Nemotron", "Output") == "word"
    assert cell("OpenAI Realtime", "Output") == "phrase"
    assert cell("Parakeet", "Output") == "correcting"
    assert cell("Mistral API", "Output") == "after stop"
    assert cell("Parakeet", "Audio") == "local"
    assert cell("OpenAI API", "Audio") == "cloud"
    # A stream URL on this machine is local too (capabilities.entry).
    assert cell("Deepgram Nova-3", "Audio") == "cloud; local at localhost"
    # The same API on this machine is local and free (capabilities.for_api).
    assert cell("Whisper API server", "Audio") == "cloud; local at localhost"
    assert cell("OpenAI-compatible API", "Audio") == "cloud; local at localhost"


def test_languages():
    assert cell("Parakeet", "Languages") == "can't be set; detects"
    assert (
        cell("Nemotron", "Languages")
        == f"{len(nemotron.LANG_IDS)} codes; detects without one"
    )
    assert cell("Deepgram Nova-3", "Languages") == "any code; `multi` without one"
    assert cell("Whisper", "Languages") == "any code; detects without one"
    assert f"Nemotron's {len(nemotron.LANG_IDS)} codes: en, es," in comparison.table()


def test_vocabulary_balance_and_extra():
    assert cell("Whisper", "Vocabulary hint") == "`hotwords`"
    assert cell("Mistral Voxtral Realtime", "Vocabulary hint") == "`context_bias`"
    assert cell("Parakeet", "Vocabulary hint") == "none"
    assert cell("Deepgram API", "Balance") == "yes"
    assert cell("OpenAI API", "Balance") == "no"
    assert cell("Whisper", "Extra") == "`local`"
    # Whisper loads beside a local engine; not for a cloud one with final_engine api.
    assert cell("Parakeet", "Extra") == "`local`, `parakeet`"
    assert cell("Nemotron", "Extra") == "`local`, `nemotron`"
    assert cell("Mistral Voxtral Realtime", "Extra") == (
        "`realtime` (`local` too without `final_engine: api`)"
    )
    assert cell("OpenRouter API", "Extra") == "none"


PRICE = f"USD per minute ({capabilities.PRICE_DATE})"


def test_prices():
    assert cell("Nemotron", PRICE) == "free"
    assert cell("Deepgram Nova-3", PRICE) == (
        "$0.0048 (`nova-3`), $0.0058 with `multi`; free at localhost"
    )
    # The default model first, then the others.
    assert cell("OpenAI Realtime", PRICE).startswith(
        "$0.003 (`gpt-4o-mini-transcribe`); `gpt-4o-transcribe` $0.006"
    )
    # whisper-1 by default, which Mistral doesn't price.
    assert cell("Mistral API", PRICE) == (
        "by model: `voxtral-mini-transcribe-3` $0.0035, `voxtral-small-transcribe-3` $0.004"
    )
    assert cell("OpenRouter API", PRICE) == "unknown"
    # A server or compatible API on this machine is free (capabilities.for_api).
    assert cell("Whisper API server", PRICE) == "unknown; free at localhost"
    assert cell("OpenAI-compatible API", PRICE) == "unknown; free at localhost"
    assert cell("OpenAI API", PRICE).endswith("$0.003")


def test_the_table_follows_the_entries(monkeypatch):
    entries = dict(capabilities.ENTRIES)
    entries["deepgram-realtime"] = dataclasses.replace(
        entries["deepgram-realtime"], cost_per_min=0.0077, output="word", balance=None
    )
    monkeypatch.setattr(capabilities, "ENTRIES", entries)
    assert cell("Deepgram Nova-3", PRICE).startswith("$0.0077")
    assert cell("Deepgram Nova-3", "Output") == "word"
    assert cell("Deepgram Nova-3", "Balance") == "no"


def test_no_cell_breaks_the_table():
    for cells in rows().values():
        assert all(c and "|" not in c and "\n" not in c for c in cells), cells


TEXT = f"intro\n{comparison.BEGIN}\nold table\n{comparison.END}\noutro\n"


def test_replace_puts_the_table_between_the_markers():
    new = comparison.replace(TEXT)
    assert new.startswith(f"intro\n{comparison.BEGIN}\n\n| Engine |")
    assert new.endswith(f".\n\n{comparison.END}\noutro\n")
    assert "old table" not in new
    assert comparison.replace(new) == new


@pytest.mark.parametrize(
    "text",
    [
        "no markers",
        comparison.BEGIN,
        comparison.END,
        f"{comparison.END}\n{comparison.BEGIN}",
    ],
)
def test_replace_needs_both_markers_in_order(text):
    with pytest.raises(ValueError):
        comparison.replace(text)


def test_main_rewrites_a_file_and_leaves_an_up_to_date_one(tmp_path, capsys):
    path = tmp_path / "README.md"
    path.write_text(TEXT, encoding="utf-8")
    assert comparison.main([str(path)]) == 0
    assert path.read_text(encoding="utf-8") == comparison.replace(TEXT)
    assert "table updated" in capsys.readouterr().out
    assert comparison.main([str(path)]) == 0
    assert "up to date" in capsys.readouterr().out


def test_replace_skips_an_end_marker_before_the_begin_marker():
    text = f"{comparison.END}\n{TEXT}"
    assert comparison.replace(text) == f"{comparison.END}\n{comparison.replace(TEXT)}"


@pytest.mark.parametrize("content", [None, "no markers\n"])
def test_main_says_what_is_wrong_in_one_line(tmp_path, capsys, content):
    path = tmp_path / "README.md"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert comparison.main([str(path)]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"{path}: ") and err.count("\n") == 1
    assert content is None or "followed by" in err
    assert "Traceback" not in err


def test_the_table_starts_with_its_header_and_ends_with_nemotrons_codes():
    lines = comparison.table().splitlines()
    assert lines[0] == "| " + " | ".join(comparison.COLUMNS) + " |"
    assert lines[1] == "|---" * len(comparison.COLUMNS) + "|"
    assert lines[-2] == ""
    assert lines[-1].startswith("Nemotron's ")


def test_an_entry_that_cannot_detect_shows_only_its_codes(monkeypatch):
    entries = dict(capabilities.ENTRIES)
    entries["nemotron"] = dataclasses.replace(entries["nemotron"], detects_language=False)
    monkeypatch.setattr(capabilities, "ENTRIES", entries)
    assert cell("Nemotron", "Languages") == f"{len(nemotron.LANG_IDS)} codes"


def test_replace_takes_the_first_marked_part_and_its_end():
    first = f"{comparison.BEGIN}\nold\n{comparison.END}\n"
    second = f"{comparison.BEGIN}\nkept\n{comparison.END}\n"
    new = comparison.replace(first + second)
    assert new.startswith(comparison.BEGIN + "\n\n| Engine |")
    assert new.endswith(second) and "old" not in new


def test_replace_skips_an_end_marker_long_before_the_begin_marker():
    text = "x" * 300 + f"{comparison.END}\n{TEXT}"
    assert comparison.replace(text) == "x" * 300 + f"{comparison.END}\n{comparison.replace(TEXT)}"


def test_replace_needs_a_begin_marker_even_after_a_long_text():
    with pytest.raises(ValueError, match="followed by"):
        comparison.replace("x" * 300 + comparison.END)


def test_main_rewrites_readme_md_by_default(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "README.md").write_text(TEXT, encoding="utf-8")
    monkeypatch.setattr(comparison.sys, "argv", ["comparison"])
    assert comparison.main() == 0
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == comparison.replace(TEXT)
    monkeypatch.setattr(comparison.sys, "argv", ["comparison", "other.md"])
    (tmp_path / "other.md").write_text(TEXT, encoding="utf-8")
    assert comparison.main() == 0
    assert (tmp_path / "other.md").read_text(encoding="utf-8") == comparison.replace(TEXT)
