"""Profiles merged on top of the config (#89). No display needed."""

import errno
import os
import subprocess
import sys

import pytest

from talktype import profiles


def test_mappings_merge_key_by_key_at_every_depth():
    base = {
        "transcription": {"mode": "local", "model": "base", "inner": {"a": 1, "b": 2}}
    }
    overlay = {"transcription": {"mode": "api", "inner": {"b": 3}}}
    assert profiles.merge(base, overlay) == {
        "transcription": {"mode": "api", "model": "base", "inner": {"a": 1, "b": 3}}
    }


def test_other_values_and_lists_replace():
    base = {
        "text": {"vocabulary": ["ONNX", "LiveKit"]},
        "replacements": {"onyx": "onnx"},
    }
    overlay = {"text": {"vocabulary": ["Parakeet"]}, "replacements": None}
    assert profiles.merge(base, overlay) == {
        "text": {"vocabulary": ["Parakeet"]},
        "replacements": None,
    }


def test_merge_changes_neither_input():
    base = {"a": {"b": 1}}
    overlay = {"a": {"c": 2}}
    profiles.merge(base, overlay)
    assert base == {"a": {"b": 1}} and overlay == {"a": {"c": 2}}


def test_a_missing_profile_is_none_and_a_dangling_link_too(tmp_path):
    assert profiles.read(tmp_path / "profile.yaml") is None
    (tmp_path / "link.yaml").symlink_to(tmp_path / "gone.yaml")
    assert profiles.read(tmp_path / "link.yaml") is None


def test_an_empty_or_comment_only_profile_is_named_and_empty(tmp_path):
    path = tmp_path / "quiet.yaml"
    path.write_text("# nothing yet\n\n")
    assert profiles.read(path) == profiles.Profile("quiet", {})


def test_a_linked_profile_is_named_after_its_target(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "api.yaml").write_text("transcription: {mode: api}\n")
    link = tmp_path / "profile.yaml"
    link.symlink_to(tmp_path / "profiles" / "api.yaml")
    assert profiles.read(link) == profiles.Profile(
        "api", {"transcription": {"mode": "api"}}
    )


@pytest.mark.parametrize(
    "content, message",
    [
        (b"- a\n- b\n", "must be a mapping, got list"),
        (b"a: [\n", "can't be read"),
        (b"null\n", "must be a mapping, got null"),
        (b"~\n", "must be a mapping, got null"),
        (b"transcription: 5\n", "transcription must be a mapping, got int"),
        (b"hotkeys: [print]\n", "hotkeys must be a mapping, got list"),
        (b"transcription: {mode: api}\n\xff\xfe\n", "can't be read"),  # not UTF-8
    ],
)
def test_a_bad_profile_is_an_error(tmp_path, content, message):
    path = tmp_path / "profile.yaml"
    path.write_bytes(content)
    with pytest.raises(profiles.ProfileError, match=message):
        profiles.read(path)


def test_a_fifo_is_refused_instead_of_blocking(tmp_path):
    fifo = tmp_path / "profile.yaml"
    os.mkfifo(fifo)
    with pytest.raises(profiles.ProfileError, match="not a regular file"):
        profiles.read(fifo)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_an_unreadable_directory_is_an_error_not_no_profile(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "profile.yaml").write_text("transcription: {mode: api}\n")
    locked.chmod(0)
    try:
        with pytest.raises(profiles.ProfileError, match="can't be checked"):
            profiles.read(locked / "profile.yaml")
    finally:
        locked.chmod(0o700)


def test_a_link_loop_is_an_error_not_a_traceback(tmp_path):
    # Devin Review on #90: RuntimeError from resolve() on Python 3.10.
    loop = tmp_path / "profile.yaml"
    loop.symlink_to(loop)
    with pytest.raises(profiles.ProfileError):
        profiles.read(loop)


# Found by mutation testing (#107): each test kills a mutant that survived.


def test_a_resolve_error_names_the_profile(tmp_path, monkeypatch):
    # Python 3.10 raises RuntimeError for a link loop in resolve(); 3.13
    # doesn't, so the error is simulated.
    def loop(self, strict=False):
        raise RuntimeError(f"Symlink loop from {self}")

    monkeypatch.setattr(profiles.Path, "resolve", loop)
    path = tmp_path / "profile.yaml"
    with pytest.raises(profiles.ProfileError) as error:
        profiles.read(path)
    assert (
        str(error.value)
        == f"profile {path} can't be resolved: Symlink loop from {path}"
    )


def test_a_check_error_names_the_cause_not_the_errno(tmp_path):
    # The strerror alone ("Not a directory"), not "[Errno 20] ...: path".
    (tmp_path / "file").write_text("")
    path = tmp_path / "file" / "profile.yaml"
    with pytest.raises(profiles.ProfileError) as error:
        profiles.read(path)
    reason = os.strerror(errno.ENOTDIR)  # the platform's wording
    assert str(error.value) == f"profile {path} can't be checked: {reason}"


def test_an_indented_comment_is_a_comment(tmp_path):
    # Only comments, one of them indented: an empty profile, not "null".
    path = tmp_path / "quiet.yaml"
    path.write_text("# nothing yet\n  # not even this\n")
    assert profiles.read(path) == profiles.Profile("quiet", {})


def test_a_profile_is_utf8_whatever_the_locale(tmp_path):
    # Read as UTF-8, not in the locale's encoding: under an ASCII locale
    # (LC_ALL=C without coercion) "Straße" still reads. A subprocess, as
    # the locale's encoding is fixed at interpreter start.
    path = tmp_path / "de.yaml"
    path.write_text("text: {vocabulary: [Straße]}\n", encoding="utf-8")
    code = (
        "import sys, pathlib; from talktype import profiles; "
        "p = profiles.read(pathlib.Path(sys.argv[1])); "
        "print(p.data == {'text': {'vocabulary': ['Stra\\xdfe']}})"
    )
    env = dict(os.environ, LC_ALL="C", PYTHONCOERCECLOCALE="0", PYTHONUTF8="0")
    done = subprocess.run(
        [sys.executable, "-c", code, str(path)], env=env, capture_output=True, text=True
    )
    assert done.stdout.strip() == "True", done.stderr


# Profiles in folders below profiles/ (#129)


def nested(tmp_path):
    root = tmp_path / "profiles"
    (root / "api").mkdir(parents=True)
    (root / "api" / "openai.yaml").write_text("transcription: {mode: api}\n")
    link = tmp_path / "profile.yaml"
    os.symlink("profiles/api/openai.yaml", link)
    return root, link


def test_with_the_profiles_directory_a_nested_profile_is_named_by_its_path(
    tmp_path,
):
    root, link = nested(tmp_path)
    assert profiles.read(link, root) == profiles.Profile(
        "api/openai", {"transcription": {"mode": "api"}}, True
    )
    # Named directly (--profile PATH), too.
    assert profiles.read(root / "api" / "openai.yaml", root).name == "api/openai"


def test_without_it_the_name_is_the_files_as_before(tmp_path):
    _, link = nested(tmp_path)
    assert profiles.read(link).name == "openai"


def test_the_name_is_the_entry_the_link_points_at(tmp_path):
    # profiles/work.yaml -> api/openai.yaml is the profile work, as
    # talktype-profile lists and marks it.
    root, link = nested(tmp_path)
    os.symlink("api/openai.yaml", root / "work.yaml")
    link.unlink()
    os.symlink("profiles/work.yaml", link)
    assert profiles.read(link, root).name == "work"


def test_a_path_in_the_directory_is_named_by_itself_not_its_link(tmp_path):
    # Review on #131: --profile profiles/work/openai.yaml, a link to
    # ../api/openai.yaml, is work/openai, as through profile.yaml.
    root, _ = nested(tmp_path)
    (root / "work").mkdir()
    os.symlink("../api/openai.yaml", root / "work" / "openai.yaml")
    profile = profiles.read(root / "work" / "openai.yaml", root)
    assert profile == profiles.Profile(
        "work/openai", {"transcription": {"mode": "api"}}, True
    )


def test_a_profile_outside_the_directory_is_named_by_its_file(tmp_path):
    root, link = nested(tmp_path)
    (tmp_path / "elsewhere.yaml").write_text("{}\n")
    link.unlink()
    os.symlink("elsewhere.yaml", link)
    assert profiles.read(link, root).name == "elsewhere"


def test_a_config_directory_that_is_a_link_still_names_nested_profiles(tmp_path):
    # ~/.config/talktype -> dotfiles: as written (through the link) and as
    # resolved (a link written with the real path) both name api/openai.
    real = tmp_path / "dotfiles"
    real.mkdir()
    nested(real)
    config = tmp_path / "config"
    os.symlink(real, config)
    link = config / "profile.yaml"
    assert profiles.read(link, config / "profiles").name == "api/openai"
    link.unlink()
    os.symlink(real / "profiles" / "api" / "openai.yaml", link)
    assert profiles.read(link, config / "profiles").name == "api/openai"


def test_through_the_real_path_an_aliased_entry_keeps_its_name(tmp_path):
    # Review on #131: profiles/work/openai.yaml -> ../api/openai.yaml,
    # linked with the real path of a config directory that is a link, is
    # work/openai (as listed), not the file it links to.
    real = tmp_path / "dotfiles"
    real.mkdir()
    root, link = nested(real)
    (root / "work").mkdir()
    os.symlink("../api/openai.yaml", root / "work" / "openai.yaml")
    config = tmp_path / "config"
    os.symlink(real, config)
    link.unlink()
    os.symlink(real / "profiles" / "work" / "openai.yaml", link)
    assert profiles.read(config / "profile.yaml", config / "profiles").name == (
        "work/openai"
    )


def test_dot_dot_after_a_linked_folder_is_named_as_the_system_reads_it(tmp_path):
    # Review on #131: profiles/work -> shared/, so profiles/work/../x.yaml
    # is shared/../x.yaml, outside profiles/; written-form collapsing would
    # call it the flat profile x.
    root, link = nested(tmp_path)
    (root / "secret.yaml").write_text("{}\n")
    shared = tmp_path / "elsewhere" / "shared"
    shared.mkdir(parents=True)
    (shared.parent / "secret.yaml").write_text("outside: true\n")
    os.symlink(shared, root / "work")
    link.unlink()
    os.symlink("profiles/work/../secret.yaml", link)
    profile = profiles.read(link, root)
    assert profile == profiles.Profile("secret", {"outside": True})
    assert profiles.name_in(tmp_path / "profiles/work/../secret.yaml", root) is None
    # Without a linked folder, `..` still names what it reaches.
    assert profiles.name_in(tmp_path / "profiles/api/../secret.yaml", root) == "secret"


def test_a_redundant_dot_dot_keeps_a_linked_folders_name(tmp_path):
    # Review on #131: profiles/api/../work/openai.yaml, with work a link
    # to a folder elsewhere, is still the listed profile work/openai.
    root, _ = nested(tmp_path)
    team = tmp_path / "dotfiles" / "team"
    team.mkdir(parents=True)
    (team / "openai.yaml").write_text("{}\n")
    os.symlink(team, root / "work")
    entry = tmp_path / "profiles" / "api" / ".." / "work" / "openai.yaml"
    assert profiles.name_in(entry, root) == "work/openai"


def test_name_in_never_leaves_the_directory(tmp_path):
    root = tmp_path / "profiles"
    assert profiles.name_in(root / ".." / "x.yaml", root) is None
    assert profiles.name_in(root, root) is None
    assert profiles.name_in(root / "a" / "b.yaml", root) == "a/b"
