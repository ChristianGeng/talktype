"""emacssocket: which Emacs server sockets TalkType tries, and in which order (#151)."""

import os
import socket as sockets

import pytest

from talktype import emacssocket

UID = os.getuid()


def make_sockets(directory, *names):
    os.makedirs(directory, mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    for name in names:
        s = sockets.socket(sockets.AF_UNIX)
        s.bind(os.path.join(directory, name))
        s.close()


@pytest.mark.parametrize(
    "environ, dirs",
    [
        ({"XDG_RUNTIME_DIR": "/run/user/1000"}, ["/run/user/1000/emacs", "/tmp/emacs1000"]),
        ({}, ["/tmp/emacs1000"]),
        ({"TMPDIR": "/var/tmp"}, ["/var/tmp/emacs1000"]),
        ({"XDG_RUNTIME_DIR": "", "TMPDIR": ""}, ["/tmp/emacs1000"]),
    ],
)
def test_socket_dirs_as_emacsclient_looks(environ, dirs):
    assert emacssocket.socket_dirs(environ, 1000) == dirs


def test_sockets_in_lists_sockets_only_server_first(tmp_path):
    make_sockets(tmp_path, "doom", "server", "aaa")
    (tmp_path / "notes").write_text("not a socket")
    (tmp_path / "sub").mkdir()
    assert emacssocket.sockets_in(str(tmp_path), UID) == [
        str(tmp_path / "server"), str(tmp_path / "aaa"), str(tmp_path / "doom"),
    ]


def test_sockets_in_a_missing_directory_are_none(tmp_path):
    assert emacssocket.sockets_in(str(tmp_path / "missing"), UID) == []


@pytest.mark.parametrize("mode", [0o750, 0o705, 0o701, 0o710])
def test_a_directory_others_may_enter_is_not_trusted(tmp_path, mode):
    """Claude review: anyone can create /tmp/emacs<uid> first, and its
    socket would get every dictation. emacsclient refuses such a
    directory for a socket name, and so does the search."""
    make_sockets(tmp_path, "doom")
    os.chmod(tmp_path, mode)
    assert emacssocket.sockets_in(str(tmp_path), UID) == []


def test_a_directory_of_another_user_is_not_trusted(tmp_path):
    make_sockets(tmp_path, "doom")
    assert emacssocket.sockets_in(str(tmp_path), UID + 1) == []


def test_sockets_in_skips_a_dangling_link_and_goes_on(tmp_path):
    make_sockets(tmp_path, "a", "b", "c", "d", "e")
    for name in ("0-gone", "f-gone", "z-gone"):
        (tmp_path / name).symlink_to(tmp_path / "missing")
    assert emacssocket.sockets_in(str(tmp_path), UID) == [
        str(tmp_path / n) for n in ("a", "b", "c", "d", "e")
    ]


def test_a_link_to_a_socket_is_a_socket(tmp_path):
    make_sockets(tmp_path / "real", "doom")
    os.chmod(tmp_path, 0o700)
    (tmp_path / "doom").symlink_to(tmp_path / "real" / "doom")
    assert emacssocket.sockets_in(str(tmp_path), UID) == [str(tmp_path / "doom")]


@pytest.mark.parametrize(
    "socket, name",
    [(None, "server"), ("", "server"), ("doom", "doom"), ("/run/user/1000/emacs/doom", "doom")],
)
def test_name(socket, name):
    assert emacssocket.name(socket) == name


def test_resolve_a_path_is_that_file(tmp_path):
    assert emacssocket.resolve("/custom/emacs/work", [str(tmp_path)]) == "/custom/emacs/work"


def test_resolve_a_name_in_the_first_directory_that_has_it(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    make_sockets(second, "doom")
    os.makedirs(first)
    dirs = [str(first), str(second)]
    assert emacssocket.resolve("doom", dirs) == str(second / "doom")
    assert emacssocket.resolve("work", dirs) == str(first / "work")  # where it would be
    assert emacssocket.resolve(None, dirs) == str(first / "server")
    assert emacssocket.resolve("doom", []) == "doom"


def test_resolve_follows_links(tmp_path):
    make_sockets(tmp_path / "real", "doom")
    (tmp_path / "doom").symlink_to(tmp_path / "real" / "doom")
    assert emacssocket.resolve(str(tmp_path / "doom"), []) == str(tmp_path / "real" / "doom")


@pytest.mark.parametrize(
    "configured, env, found, order",
    [
        # The configured socket alone: the user said which.
        ("work", "doom", ["/r/emacs/server"], ["work"]),
        # The incident: no config, no EMACS_SOCKET_NAME, only the directory.
        (None, None, ["/r/emacs/server", "/r/emacs/doom"], ["/r/emacs/server", "/r/emacs/doom"]),
        # EMACS_SOCKET_NAME first; the found socket it names is the same one.
        (None, "doom", ["/r/emacs/server", "/r/emacs/doom"], ["doom", "/r/emacs/server"]),
        # The same name in two directories: two servers, both tried
        # (CodeRabbit, Claude review): the first may be stale.
        (
            None, None, ["/r/emacs/doom", "/tmp/emacs1000/doom"],
            ["/r/emacs/doom", "/tmp/emacs1000/doom"],
        ),
        (None, None, ["/r/emacs/doom", "/r/emacs/doom"], ["/r/emacs/doom"]),
        # Nothing found: emacsclient's default, as before.
        (None, None, [], [None]),
        (None, "", [], [None]),
    ],
)
def test_candidates(configured, env, found, order):
    assert emacssocket.candidates(configured, env, found, ["/r/emacs"]) == order


@pytest.mark.parametrize(
    "cmdline, environ, socket",
    [
        (["emacsclient", "-nw"], {}, "server"),
        (["emacsclient", "-s", "work", "-nw"], {}, "work"),
        (["emacsclient", "-swork", "-nw"], {}, "work"),
        (["emacsclient", "--socket-name=work", "-t"], {}, "work"),
        (
            ["emacsclient", "--socket-name", "/run/user/1000/emacs/work", "-t"],
            {},
            "/run/user/1000/emacs/work",  # as given: compared by resolve()
        ),
        (["emacsclient", "-s", "", "-nw"], {}, "server"),
        (["emacsclient", "-f", "~/.emacs.d/server/tcp", "-nw"], {}, ""),
        (["emacsclient", "-f~/.emacs.d/server/tcp", "-nw"], {}, ""),
        (["emacsclient", "--server-file", "/x/tcp", "-nw"], {}, ""),
        (["emacsclient", "--server-file=/x/tcp", "-nw"], {}, ""),
        (["emacsclient", "-F", "((width . 80))", "-c"], {}, "server"),  # frame parameters
        (["emacsclient", "-s"], {}, "server"),  # -s without a name
        (["emacsclient", "--socket-name="], {}, "server"),
        (["emacsclient", "-s"], {}, "server"),
        (["emacsclient", "--socket-name=we=ird"], {}, "we=ird"),
        # Without -s: the process's own EMACS_SOCKET_NAME, as emacsclient reads it.
        (["emacsclient", "-nw"], {"EMACS_SOCKET_NAME": "doom"}, "doom"),
        (["emacsclient", "-nw"], {"EMACS_SOCKET_NAME": "/custom/doom"}, "/custom/doom"),
        (["emacsclient", "-s", "work", "-nw"], {"EMACS_SOCKET_NAME": "doom"}, "work"),
        (["emacsclient", "-nw"], {"EMACS_SERVER_FILE": "/x/tcp"}, ""),
        (["emacsclient", "-nw"], None, "server"),
    ],
)
def test_client_socket(cmdline, environ, socket):
    assert emacssocket.client_socket(cmdline, environ) == socket


def test_a_socket_of_another_user_does_not_count(tmp_path, monkeypatch):
    """In a directory that passes as the other user's, the test's own
    sockets belong to someone else."""
    make_sockets(tmp_path, "doom")
    other = UID + 1
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        info = real_stat(path, *args, **kwargs)
        if os.fspath(path) == str(tmp_path):
            return os.stat_result((0o40700, *info[1:4], other, *info[5:]))
        return info

    monkeypatch.setattr(emacssocket.os, "stat", stat)
    assert emacssocket.sockets_in(str(tmp_path), other) == []



def test_client_dirs_are_the_clients_own():
    assert emacssocket.client_dirs({"XDG_RUNTIME_DIR": "/run/user/7"}, 7, ["/own"]) == [
        "/run/user/7/emacs", "/tmp/emacs7",
    ]
    assert emacssocket.client_dirs({}, 7, ["/own"]) == ["/own"]  # environment unreadable


@pytest.mark.parametrize(
    "socket, cwd, path",
    [
        ("./doom", "/home/ada/sockets", "/home/ada/sockets/./doom"),  # Devin Review
        ("sub/doom", "/home/ada", "/home/ada/sub/doom"),
        ("./doom", None, "./doom"),
        ("/abs/doom", "/home/ada", "/abs/doom"),
        ("doom", "/home/ada", "doom"),  # a name, looked up in the socket directories
    ],
)
def test_client_path(socket, cwd, path):
    assert emacssocket.client_path(socket, cwd) == path
