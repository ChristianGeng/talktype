"""emacssocket: which Emacs server sockets TalkType tries, and in which order (#151)."""

import os
import socket as sockets

import pytest

from talktype import emacssocket


def make_sockets(directory, *names):
    os.makedirs(directory, exist_ok=True)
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
    assert emacssocket.sockets_in(str(tmp_path)) == [
        str(tmp_path / "server"), str(tmp_path / "aaa"), str(tmp_path / "doom"),
    ]


def test_sockets_in_a_missing_directory_are_none(tmp_path):
    assert emacssocket.sockets_in(str(tmp_path / "missing")) == []


@pytest.mark.parametrize(
    "socket, name",
    [(None, "server"), ("", "server"), ("doom", "doom"), ("/run/user/1000/emacs/doom", "doom")],
)
def test_name(socket, name):
    assert emacssocket.name(socket) == name


@pytest.mark.parametrize(
    "configured, env, found, order",
    [
        # The configured socket alone: the user said which.
        ("work", "doom", ["/r/emacs/server"], ["work"]),
        # The incident: no config, no EMACS_SOCKET_NAME, only the directory.
        (None, None, ["/r/emacs/server", "/r/emacs/doom"], ["/r/emacs/server", "/r/emacs/doom"]),
        (None, "doom", ["/r/emacs/server", "/r/emacs/doom"], ["doom", "/r/emacs/server"]),
        # The same name in both directories: emacsclient takes the first.
        (None, None, ["/r/emacs/doom", "/tmp/emacs1000/doom"], ["/r/emacs/doom"]),
        # Nothing found: emacsclient's default, as before.
        (None, None, [], [None]),
        (None, "", [], [None]),
    ],
)
def test_candidates(configured, env, found, order):
    assert emacssocket.candidates(configured, env, found) == order


@pytest.mark.parametrize(
    "cmdline, environ, socket",
    [
        (["emacsclient", "-nw"], {}, "server"),
        (["emacsclient", "-s", "work", "-nw"], {}, "work"),
        (["emacsclient", "-swork", "-nw"], {}, "work"),
        (["emacsclient", "--socket-name=work", "-t"], {}, "work"),
        (["emacsclient", "--socket-name", "/run/user/1000/emacs/work", "-t"], {}, "work"),
        (["emacsclient", "-s", "", "-nw"], {}, "server"),
        (["emacsclient", "-f", "~/.emacs.d/server/tcp", "-nw"], {}, ""),
        (["emacsclient", "-f~/.emacs.d/server/tcp", "-nw"], {}, ""),
        (["emacsclient", "--server-file", "/x/tcp", "-nw"], {}, ""),
        (["emacsclient", "--server-file=/x/tcp", "-nw"], {}, ""),
        (["emacsclient", "-F", "((width . 80))", "-c"], {}, "server"),  # frame parameters
        (["emacsclient", "-s"], {}, "server"),  # -s without a name
        (["emacsclient", "--socket-name="], {}, "server"),
        (["emacsclient", "--socket-name=we=ird"], {}, "we=ird"),
        # Without -s: the process's own EMACS_SOCKET_NAME, as emacsclient reads it.
        (["emacsclient", "-nw"], {"EMACS_SOCKET_NAME": "doom"}, "doom"),
        (["emacsclient", "-s", "work", "-nw"], {"EMACS_SOCKET_NAME": "doom"}, "work"),
        (["emacsclient", "-nw"], {"EMACS_SERVER_FILE": "/x/tcp"}, ""),
        (["emacsclient", "-nw"], None, "server"),
    ],
)
def test_client_socket(cmdline, environ, socket):
    assert emacssocket.client_socket(cmdline, environ) == socket


def test_sockets_in_skips_a_dangling_link_and_goes_on(tmp_path):
    make_sockets(tmp_path, "a", "b", "c", "d", "e")
    for name in ("0-gone", "f-gone", "z-gone"):
        (tmp_path / name).symlink_to(tmp_path / "missing")
    assert emacssocket.sockets_in(str(tmp_path)) == [
        str(tmp_path / n) for n in ("a", "b", "c", "d", "e")
    ]


def test_a_link_to_a_socket_is_a_socket(tmp_path):
    make_sockets(tmp_path / "real", "doom")
    (tmp_path / "doom").symlink_to(tmp_path / "real" / "doom")
    assert emacssocket.sockets_in(str(tmp_path)) == [str(tmp_path / "doom")]
