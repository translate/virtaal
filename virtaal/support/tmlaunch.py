#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Starting the local TM server (tmserver.py) and learning its URL.

Run as a module, it checks that servers started together each listen
on a port of their own, in a packaged build:

    virtaal --run-module virtaal.support.tmlaunch <output file>
"""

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


def self_check(folder):
    """Start two servers on one port, as Virtaal windows opened together
    do, and one that can't listen; a report of what each does."""
    import os
    import socket
    import threading
    import urllib.error
    import urllib.request

    def command(bind, port, name):
        return helperprocess.command('virtaal.support.tmserver') + [
            '-b',
            bind,
            '-p',
            str(port),
            '-d',
            os.path.join(folder, name),
        ]

    def status(url, token):
        request = urllib.request.Request(
            url + '/en/fr/unit/owl', headers={tmauth.TOKEN_HEADER: token}
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def url_within(process, seconds=60):
        """read_url(), or None if C{process} prints no URL in time (an
        error dialog keeps it running)."""
        found = []
        reader = threading.Thread(
            target=lambda: found.append(read_url(process.stdout)), daemon=True
        )
        reader.start()
        reader.join(seconds)
        return found[0] if found else None

    def stop(process):
        process.kill()
        process.communicate()

    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    servers = []
    try:
        for name in ('a.db', 'b.db'):
            servers.append(start(command('localhost', port, name)))
        urls = [url_within(process) for process, _token in servers]
        tokens = [token for _process, token in servers]
        report = ['urls: %s' % ('distinct' if None not in urls and len(set(urls)) == 2 else urls)]
        if None not in urls:
            report.append('own token: %s' % ' '.join(str(status(*a)) for a in zip(urls, tokens)))
            others = zip(urls, reversed(tokens))
            report.append('other token: %s' % ' '.join(str(status(*a)) for a in others))
    finally:
        for process, _token in servers:
            stop(process)
    # TEST-NET-1: no address of this host.
    process, _token = start(command('192.0.2.1', port, 'c.db'))
    try:
        url = url_within(process, 30)
        code = process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        code = 'none (still running)'
    finally:
        stop(process)
    report.append('unlistenable: url %s, exit code %s' % (url, code))
    return '\n'.join(report) + '\n'


if __name__ == '__main__':
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        result = self_check(folder)
    if len(sys.argv) > 1:
        with open(sys.argv[1], 'w', encoding='utf-8') as f:
            f.write(result)
    else:
        sys.stdout.write(result)
