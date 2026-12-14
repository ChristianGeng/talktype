"""The documented setup lists what the code and CI need, and the engine
comparison in the docs says what the code does (#140)."""

import re
from pathlib import Path

import pytest
import yaml

from talktype import (
    capabilities,
    comparison,
    deepgram,
    elevenlabs,
    mistral_realtime,
    nemotron,
    profiles,
    realtime,
    speechmatics,
)

ROOT = Path(__file__).resolve().parent.parent

# Packages CI installs that the documented setup leaves out on purpose.
# pulseaudio: the runner has no sound server, which PortAudio 19.7 needs
# to initialise (#84); a desktop runs one already, and installing
# pulseaudio there would replace pipewire-pulse.
CI_ONLY = {"pulseaudio"}


def packages(line, command):
    words = re.split(r"\s+", line.split(command, 1)[1].strip())
    return {word for word in words if not word.startswith("-")}


def apt_packages(path, command):
    line = next(
        line for line in (ROOT / path).read_text().splitlines() if command in line
    )
    return packages(line, command)


def ci_packages():
    """Every package any `apt-get install` line of the workflow installs."""
    command = "apt-get install"
    lines = (ROOT / ".github/workflows/tests.yml").read_text().splitlines()
    return set().union(*(packages(line, command) for line in lines if command in line))


def test_ci_packages_finds_the_main_install_line():
    # Without it the check below would compare an empty set and pass.
    assert {"libportaudio2", "xvfb", "sakura"} <= ci_packages()


def test_claude_md_installs_what_ci_installs():
    ci = ci_packages() - CI_ONLY
    documented = apt_packages("CLAUDE.md", "sudo apt install")
    assert ci <= documented, ci - documented


def test_ci_still_installs_what_the_docs_leave_out():
    assert CI_ONLY <= ci_packages(), CI_ONLY - ci_packages()


def test_the_docs_leave_out_what_only_ci_installs():
    # Otherwise CI_ONLY could hide a package the docs need from the check.
    documented = apt_packages("CLAUDE.md", "sudo apt install")
    assert CI_ONLY.isdisjoint(documented), CI_ONLY & documented


def test_the_install_lines_have_what_terminal_paste_needs():
    for path in ("CLAUDE.md", "README.md"):
        assert {"xdotool", "xclip"} <= apt_packages(path, "sudo apt install"), path


# The engine comparison and the sample profiles (#140).

README = (ROOT / "README.md").read_text(encoding="utf-8")
PROVIDERS = (ROOT / "docs/providers.md").read_text(encoding="utf-8")
PROFILE_BLOCK = re.compile(
    r"```yaml\n# ~/\.config/talktype/profiles/(\S+)\.yaml.*?```", re.S
)
# Each sample profile: the stream and final entries it runs, and where
# the retry goes.
SAMPLE_PROFILES = {
    "api/openai-after-stop": (None, "openai-api", "openai-api"),
    "api/openai-phrases": ("openai-realtime", None, "openai-api"),
    "api/mistral-after-stop": (None, "mistral-api", "mistral-api"),
    "api/mistral-live": ("mistral-realtime", None, "mistral-api"),
    "api/deepgram-live": ("deepgram-realtime", None, "deepgram-api"),
    "api/elevenlabs-live": ("elevenlabs-realtime", None, "elevenlabs-api"),
    "api/gemini-live": ("gemini-realtime", None, "whisper"),
    "api/speechmatics-live": ("speechmatics-realtime", None, "speechmatics-api"),
    "api/soniox-live": ("soniox-realtime", None, "whisper"),
    "api/assemblyai-live": ("assemblyai-realtime", None, "whisper"),
    "api/gladia-live": ("gladia-realtime", None, "whisper"),
    "local/nemotron": ("nemotron", None, "whisper"),
    "local/parakeet": ("parakeet", "parakeet", "whisper"),
    "mixed/nemotron-openai": ("nemotron", None, "openai-api"),
}


API_CONFIG = {
    "transcription": {
        "mode": "local",
        "streaming": True,
        "stream_engine": "whisper",
        "final_engine": "api",
        "api_url": "https://api.groq.com/openai/v1/audio/transcriptions",
        "api_key_command": "echo key",
    }
}


def profile_blocks(text):
    return {m.group(1): m.group(0) for m in PROFILE_BLOCK.finditer(text)}


def test_the_readme_table_is_what_the_code_generates():
    assert comparison.replace(README) == README, (
        "README.md's comparison table differs from capabilities.ENTRIES; "
        "run: uv run python -m talktype.comparison README.md"
    )


def test_the_sample_profiles_have_the_grouped_names():
    assert set(profile_blocks(README)) == set(SAMPLE_PROFILES)
    assert set(profile_blocks(PROVIDERS)) == set(SAMPLE_PROFILES)


def test_providers_md_shows_the_readme_profiles_as_they_are():
    assert profile_blocks(PROVIDERS) == profile_blocks(README)


@pytest.mark.parametrize("name", sorted(SAMPLE_PROFILES))
def test_each_sample_profile_runs_the_engines_its_name_says(name):
    block = profile_blocks(README)[name]
    profile = yaml.safe_load(block.removeprefix("```yaml\n").removesuffix("```"))
    stream, final, retry = SAMPLE_PROFILES[name]
    # Alone, and on top of a config.yaml that sends to an API after the stop:
    # a profile inherits what it doesn't set.
    for config in (profile, profiles.merge(API_CONFIG, profile)):
        setup = capabilities.capabilities_for(config)
        assert (setup.stream.name if setup.stream else None) == stream
        assert (setup.final.name if setup.final else None) == final
        assert setup.retry.name == retry


def test_key_commands_in_the_docs_are_generic_examples():
    for text in (README, PROVIDERS):
        commands = re.findall(r"gopass show -o (\S+)", text)
        assert commands
        for command in commands:
            assert re.fullmatch(r"api/[\w/-]+", command.strip("`'\")")), command


def test_providers_md_states_what_the_code_sets():
    """The numbers and defaults providers.md names, from the code."""
    facts = [
        f"{len(nemotron.LANG_IDS)}\ncodes",
        f"after about {realtime.VAD['silence_duration_ms'] / 1000:g} s of silence",
        f"`{realtime.DEFAULT_MODEL}`",
        f"`mistral_realtime_delay_ms` (default {mistral_realtime.DEFAULT_DELAY_MS})",
        f"of {deepgram.DEFAULTS['endpointing']} ms",
        f"`{deepgram.DEFAULT_MODEL}` by default",
        "Without\na language TalkType sends `multi`",
        f"`vad_silence_threshold_secs` (TalkType sends {elevenlabs.DEFAULTS['vad_silence_threshold_secs']})",
        f"with `{elevenlabs.BATCH_MODEL}` by default",
        f"`{speechmatics.DEFAULT_URL}`",
        f"`{speechmatics.DEFAULT_MODEL}` by default",
        f"(TalkType sends {speechmatics.DEFAULT_MAX_DELAY:g} s;",
        f"`{speechmatics.BATCH_URL}`",
    ]
    for fact in facts:
        assert fact in PROVIDERS, fact
    assert deepgram.language(None) == "multi"


def slug(heading):
    """GitHub's anchor for a Markdown heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_links_from_providers_md_to_the_readme_reach_a_heading():
    anchors = {slug(h) for h in re.findall(r"^#+ (.+)$", README, re.M)}
    links = re.findall(r"\(\.\./README\.md#([^)]+)\)", PROVIDERS)
    assert links
    assert set(links) <= anchors, set(links) - anchors


def test_links_within_the_readme_reach_a_heading():
    anchors = {slug(h) for h in re.findall(r"^#+ (.+)$", README, re.M)}
    links = set(re.findall(r"\]\(#([^)]+)\)", README))
    assert {"choosing-an-engine", "usage-and-cost", "api-key"} <= links
    assert links <= anchors, links - anchors


def test_the_readme_links_providers_md():
    assert "(docs/providers.md)" in README
    assert (ROOT / "docs/providers.md").exists()
