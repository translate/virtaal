#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Starting the local TM server (tmserver.py) and learning its URL."""

import subprocess
import sys

from virtaal.support import helperprocess, tmauth


def start(command):
    """Start the TM server C{command} runs, with a new token.

    @returns: (the process, its token); read_url(process.stdout) gives
        its URL."""
    token = tmauth.new_token()
    # In the environment: other users can see a command line.
    env = helperprocess.env()
    env[tmauth.TOKEN_ENV] = token
    process = subprocess.Popen(
        command,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        # Without a stderr of Virtaal's own (the Windows build), Popen
        # would give the server a pipe that fails every write.
        stderr=None if sys.__stderr__ else subprocess.DEVNULL,
    )
    return process, token


def read_url(stream):
    """The URL the server prints on C{stream} once it listens; None if it
    exits without one."""
    for line in stream:
        line = line.decode('ascii', 'replace').strip()
        if line.startswith('http://'):
            return line
    return None
