#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""An AT-SPI client that does what a screen reader does to the apps on
the accessibility bus: it listens for their events, reads the object each
event comes from, and walks every app's accessible tree each second.
GTK code that only runs for assistive technology runs then, and its
crashes and criticals show in the fuzz results (#5142).

run_a11y.sh starts it for the whole fuzz run. --check shows a GTK window
in a child process and exits 1 unless the client sees it in time: the
bus, GTK's bridge and the client all work. On SIGTERM or SIGINT the
client prints its counts, including how many Virtaal processes it saw.

Usage:
    python devsupport/testing/fuzz/a11y_client.py [--check]
"""

import argparse
import os
import signal
import subprocess
import sys
import time

import gi

gi.require_version('Atspi', '2.0')
from gi.repository import Atspi, GLib  # noqa: E402


def unix_signal_add():
    """GLibUnix.signal_add, or GLib.unix_signal_add where GLibUnix is
    missing (GLib before 2.80) or lacks it (GLib 2.80 with PyGObject
    3.48, as on Ubuntu 24.04)."""
    try:
        gi.require_version('GLibUnix', '2.0')
        from gi.repository import GLibUnix

        return GLibUnix.signal_add
    except (ValueError, ImportError, AttributeError):
        return GLib.unix_signal_add


EVENTS = (
    'object:children-changed',
    'object:state-changed',
    'object:property-change',
    'object:text-changed',
    'object:text-caret-moved',
    'object:active-descendant-changed',
    'object:selection-changed',
    'focus:',
    'window:',
)
SPOKEN = (
    'focus:',
    'window:',
    'object:state-changed:focused',
    'object:text-',
    'object:active-descendant-changed',
)
WALK_MS = 1000
# Per app and walk: a long file's unit list alone has thousands of cells.
MAX_NODES = 400
MAX_CHILDREN = 40
MAX_DEPTH = 25
CHECK_TITLE = 'Virtaal a11y check'
CHECK_SECONDS = 30
PROBE = '''
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
window = Gtk.Window(title=%r)
window.add(Gtk.Button(label="OK"))
window.show_all()
GLib.timeout_add_seconds(%d, Gtk.main_quit)
Gtk.main()
''' % (CHECK_TITLE, CHECK_SECONDS + 10)


def _frames(app):
    """The names of an app's top-level windows."""
    names = []
    for i in range(min(app.get_child_count(), MAX_CHILDREN)):
        child = app.get_child_at_index(i)
        if child is not None:
            names.append(child.get_name() or '')
    return names


class Client:
    def __init__(self, out=sys.stdout):
        self.out = out
        self.events = self.walks = self.read = self.errors = 0
        self.virtaal = set()
        self.listener = Atspi.EventListener.new(self._on_event)
        for event in EVENTS:
            self.listener.register(event)

    def say(self, text):
        print('a11y client: ' + text, file=self.out, flush=True)

    def _read(self, accessible):
        """What a screen reader asks of an object it is about to speak."""
        accessible.get_role_name()
        accessible.get_name()
        accessible.get_description()
        accessible.get_state_set().get_states()
        if accessible.get_text_iface() is not None:
            count = Atspi.Text.get_character_count(accessible)
            Atspi.Text.get_text(accessible, 0, min(count, 200))
            Atspi.Text.get_caret_offset(accessible)
        self.read += 1

    def _on_event(self, event):
        self.events += 1
        # A screen reader speaks what gets the focus or changes text, and
        # only notes the rest.
        if not event.type.startswith(SPOKEN):
            return
        try:
            if event.source is not None:
                self._read(event.source)
        except GLib.Error:
            self.errors += 1  # the object went away meanwhile

    def _walk(self, accessible, depth, budget):
        if budget[0] <= 0 or depth > MAX_DEPTH:
            return
        budget[0] -= 1
        self._read(accessible)
        for i in range(min(accessible.get_child_count(), MAX_CHILDREN)):
            child = accessible.get_child_at_index(i)
            if child is not None:
                self._walk(child, depth + 1, budget)

    def walk_all(self):
        self.walks += 1
        try:
            desktop = Atspi.get_desktop(0)
            apps = [desktop.get_child_at_index(i) for i in range(desktop.get_child_count())]
        except GLib.Error:
            self.errors += 1
            return True
        for app in apps:
            if app is None:
                continue
            try:
                frames = _frames(app)
                if any('Virtaal' in name for name in frames):
                    pid = app.get_process_id()
                    if pid not in self.virtaal:
                        self.virtaal.add(pid)
                        self.say('sees Virtaal (pid %d)' % pid)
                self._walk(app, 0, [MAX_NODES])
            except GLib.Error:
                self.errors += 1
        return True

    def counts(self):
        return '%d events, %d walks, %d objects read, %d errors, Virtaal seen in %d processes' % (
            self.events,
            self.walks,
            self.read,
            self.errors,
            len(self.virtaal),
        )


def check():
    """Exit status 0 once a GTK window shows on the bus."""
    probe = subprocess.Popen([sys.executable, '-c', PROBE])
    try:
        deadline = time.monotonic() + CHECK_SECONDS
        while time.monotonic() < deadline:
            try:
                desktop = Atspi.get_desktop(0)
                count = desktop.get_child_count()
            except GLib.Error:
                count = 0  # the registry may still be starting
            for i in range(count):
                try:
                    app = desktop.get_child_at_index(i)
                    if app is not None and CHECK_TITLE in _frames(app):
                        print(
                            'a11y client: sees %s (%s, pid %d)'
                            % (CHECK_TITLE, app.get_name(), app.get_process_id()),
                            flush=True,
                        )
                        return 0
                except GLib.Error:
                    pass
            time.sleep(0.5)
        print(
            "a11y client: doesn't see %s after %d s" % (CHECK_TITLE, CHECK_SECONDS), file=sys.stderr
        )
        return 1
    finally:
        probe.terminate()
        probe.wait()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        '--check', action='store_true', help='Check that a GTK window shows on the bus, then exit.'
    )
    args = parser.parse_args()
    if 'NO_AT_BRIDGE' in os.environ:
        print('a11y client: NO_AT_BRIDGE is set, so GTK apps stay off the bus', file=sys.stderr)
        return 1
    Atspi.init()
    if args.check:
        return check()

    client = Client()

    def stop():
        Atspi.event_quit()
        return GLib.SOURCE_REMOVE

    signal_add = unix_signal_add()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal_add(GLib.PRIORITY_DEFAULT, signum, stop)
    GLib.timeout_add(WALK_MS, client.walk_all)
    client.say('listening')
    Atspi.event_main()
    client.say(client.counts())
    return 0


if __name__ == '__main__':
    sys.exit(main())
