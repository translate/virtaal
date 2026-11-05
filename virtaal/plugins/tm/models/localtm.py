#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os
import socket

from gi.repository import GLib

from virtaal.common import pan_app
from virtaal.common.platform import platform

from . import remotetm
from .basetmmodel import BaseTMModel


class TMModel(remotetm.TMModel):
    """This is the translation memory model."""

    __gtype_name__ = 'LocalTMModel'
    display_name = _('Local Translation Memory')
    description = _('Previous translations you have made')
    # l10n: Try to keep this as short as possible.
    shortname = _('Local TM')

    PREFETCH_MAX = 2
    default_config = {
        "prefetch": 2,
        "tmserver_bind": "localhost",
        "tmserver_port": "55555",
        "tmdb": os.path.join(pan_app.get_config_dir(), "tm.db"),
    }
    # Its own server picks a free port: nothing to set (#1647).
    settings = ()

    # While the server starts: the latest lookups and save, sent once it
    # listens. None when not waiting.
    _held_queries = None
    _held_save = None
    # Files being synced, each with the save waiting for that sync to end.
    _syncing = None

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        self.internal_name = internal_name
        self.load_config()
        self._check_config()

        command = self._build_tmserver_command(self.config["tmserver_port"], controller)
        self._launch_tmserver(command)

        # Do not use super() here, as remotetm.TMModel does a bit more than we
        # want in this case.
        BaseTMModel.__init__(self, controller)
        self._signal_tracker.connect(
            self.controller.main_controller.store_controller, "store-saved", self.push_store
        )

    def _check_config(self):
        """Replace config values the server can't use (#4340)."""
        self.config["tmserver_port"] = pan_app.config_int(
            self.config["tmserver_port"],
            int(self.default_config["tmserver_port"]),
            1,
            65535,
            "tmserver_port",
        )
        # One try here: finding a free port otherwise looks the host up
        # once per port tried, for minutes, and then fails. Resolving
        # isn't enough either: "1.5" is an address, but not this host's.
        host = self.config["tmserver_bind"]
        try:
            if not host.strip():
                raise ValueError("blank")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((host, 0))
        except (OSError, UnicodeError, ValueError, TypeError) as e:
            default = self.default_config["tmserver_bind"]
            logging.warning("Using %s for tmserver_bind: %r can't be used (%s)", default, host, e)
            self.config["tmserver_bind"] = default
        # Relative to the config folder, not wherever Virtaal was started.
        self.config["tmdb"] = os.path.join(
            pan_app.get_config_dir(), os.path.expanduser(self.config["tmdb"])
        )

    def _build_tmserver_command(self, port, controller):
        # translate-toolkit's own "tmserver" console script was removed
        # upstream between releases 3.18.1 and 3.19.0 - see
        # virtaal/support/tmserver.py, which vendors it.
        from virtaal.support import helperprocess

        command = helperprocess.command("virtaal.support.tmserver")
        command += [
            "-b",
            self.config["tmserver_bind"],
            "-p",
            str(port),
            "-d",
            self.config["tmdb"],
            "--min-similarity=%d" % controller.min_quality,
            "--max-candidates=%d" % controller.max_matches,
        ]

        if pan_app.DEBUG:
            command.append("--debug")
        return command

    def _launch_tmserver(self, command):
        logging.debug("launching tmserver with command {}".format(" ".join(command)))
        import threading

        from virtaal.support import tmlaunch

        try:
            self.tmserver, token = tmlaunch.start(command)
        except OSError:
            logging.exception('Failed to start TM server')
            raise
        # Set once the server says where it listens: on another port
        # if the configured one is taken (another Virtaal's server).
        self.tmclient = None
        self._held_queries = []
        self._held_save = None
        threading.Thread(
            target=self._wait_for_tmserver, args=(self.tmserver, token), daemon=True
        ).start()

    def _wait_for_tmserver(self, process, token):
        """In a thread: wait for the URL C{process} reports, then read
        what else it prints, until it exits."""
        from virtaal.support import tmlaunch

        url = tmlaunch.read_url(process.stdout)
        GLib.idle_add(self._tmserver_started, process, url, token)
        for _line in process.stdout:
            pass
        process.wait()

    def _tmserver_started(self, process, url, token):
        if process is not self.tmserver:
            # Stopped since.
            return False
        queries, save = self._held_queries, self._held_save
        self._held_queries = self._held_save = None
        if url is None:
            logging.warning("The local TM server didn't start")
            return False
        from virtaal.support import tmclient

        self.tmclient = tmclient.TMClient(url, token)
        if save is not None:
            self.push_store(save)
        for query_str in queries or ():
            self._request(query_str)
        return False

    def _request(self, query_str):
        if self.tmclient is not None:
            super()._request(query_str)
        elif self._held_queries is not None:
            # The current unit and the ones preloaded after it.
            held = [q for q in self._held_queries if q != query_str] + [query_str]
            self._held_queries = held[-1 - self.PREFETCH_MAX :]

    def has_cached(self, query_str):
        if self.tmclient is None:
            # Held for the server, or nothing to wait for: it never started.
            return self._held_queries is None or query_str in self._held_queries
        return super().has_cached(query_str)

    def push_store(self, store_controller):
        if self.tmclient is not None:
            self._sync_store(store_controller)
        elif self._held_queries is not None:
            self._held_save = store_controller

    def _sync_store(self, store_controller):
        """Sync the saved file into the local TM: a changed unit replaces
        its earlier target and a unit no longer translated drops out. The
        server leaves a file excluded from the TM alone."""
        key = store_key(store_controller)
        units = [
            {**remotetm.unit2dict(unit), 'key': unit.getid()}
            for unit in store_controller.store.get_units()
            if unit.istranslated()
        ]
        sync = (key, units, self.source_lang, self.target_lang)
        if self._syncing is None:
            self._syncing = {}
        # One sync per file at a time: the server could apply two out of
        # order. A save meanwhile waits, replaced by any later one.
        if key in self._syncing:
            self._syncing[key] = sync
        else:
            self._send_sync(sync)

    def _send_sync(self, sync):
        key, units, source_lang, target_lang = sync
        path, member = key
        self._syncing[key] = None
        request = self.tmclient.add_store(
            path,
            {'units': units, 'replace': True, 'member': member},
            source_lang,
            target_lang,
        )
        self.cache = {}
        self._generation += 1

        def done(*_args):
            waiting = self._syncing.pop(key, None)
            if waiting is not None and self.tmclient is not None:
                self._send_sync(waiting)

        for signal in (
            'http-success',
            'http-redirect',
            'http-client-error',
            'http-server-error',
            'http-failed',
        ):
            request.connect(signal, done)

    def upload_store(self, store_controller):
        if self.tmclient is not None:
            super().upload_store(store_controller)

    def destroy(self):
        self._signal_tracker.disconnect_all()
        # Reaped already if it exited: its PID may be another process's.
        if self.tmserver.poll() is None:
            if platform.is_windows:
                import ctypes

                ctypes.windll.kernel32.TerminateProcess(int(self.tmserver._handle), -1)
                logging.debug("killing tmserver with handle %d" % int(self.tmserver._handle))
            else:
                import signal

                os.kill(self.tmserver.pid, signal.SIGTERM)
                logging.debug("killing tmserver with pid %d" % self.tmserver.pid)
        self.tmserver = None


def store_key(store_controller):
    """The open file's store in the local TM: its real path, and for a
    bundle the bundle's with the file's path inside it."""
    bundle = store_controller.get_bundle_filename()
    filename = store_controller.store.get_filename()
    if bundle:
        return os.path.realpath(bundle), store_controller.project.get_proj_filename(filename)
    return os.path.realpath(filename), ''
