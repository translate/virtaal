#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import io
import subprocess
import sys

import pytest

from virtaal.support import helperprocess, tmlaunch
from virtaal.support.tmauth import TOKEN_ENV


@pytest.fixture
def popen(monkeypatch):
    calls = []
    monkeypatch.setattr(helperprocess, 'env', lambda: {'PYTHONPATH': '/x'})
    monkeypatch.setattr(
        subprocess, 'Popen', lambda command, **kwargs: calls.append((command, kwargs)) or 'proc'
    )
    return calls


def test_start_passes_a_new_token_in_the_environment_and_reads_stdout(popen):
    process, token = tmlaunch.start(['the', 'command'])

    [(command, kwargs)] = popen
    assert process == 'proc'
    assert command == ['the', 'command']
    assert kwargs['env'] == {'PYTHONPATH': '/x', TOKEN_ENV: token}
    assert len(token) >= 32
    assert kwargs['stdin'] == subprocess.DEVNULL
    assert kwargs['stdout'] == subprocess.PIPE
    assert kwargs['stderr'] is None
    assert tmlaunch.start(['the', 'command'])[1] != token


def test_start_without_a_stderr_of_its_own_gives_the_server_none(popen, monkeypatch):
    # The Windows build has no console.
    monkeypatch.setattr(sys, '__stderr__', None)

    tmlaunch.start(['the', 'command'])

    assert popen[0][1]['stderr'] == subprocess.DEVNULL


@pytest.mark.parametrize(
    ('output', 'url'),
    [
        (b'http://127.0.0.1:55555/tmserver\n', 'http://127.0.0.1:55555/tmserver'),
        (b'noise\r\nhttp://[::1]:5/tmserver\r\nmore\n', 'http://[::1]:5/tmserver'),
        (b'', None),
        (b'no url\n\xff\n', None),
    ],
)
def test_read_url(output, url):
    assert tmlaunch.read_url(io.BytesIO(output)) == url


def test_servers_started_on_one_port_each_answer_only_their_own_token(tmp_path):
    # Several Virtaal windows opened at once all ask for the same port.
    report = tmlaunch.self_check(str(tmp_path))

    assert report == (
        'urls: distinct\n'
        'own token: 200 200\n'
        'other token: 403 403\n'
        'unlistenable: url None, exit code 1\n'
    )
