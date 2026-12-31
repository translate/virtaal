#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import json
import logging
import os
import socket

from gi.repository import GLib

from virtaal.common import pan_app
from virtaal.common.platform import platform
from virtaal.support import inlinecodes, shareddb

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
    # (send, fail) for other requests: send() once it listens, fail() if
    # it never does.
    _held_calls = ()
    # Stores with a request under way, each with those waiting for it.
    _syncing = None
    # Store key -> what to call once its next sync is sent and taken.
    _after_sync = None

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        self.internal_name = internal_name
        self.load_config()
        self._check_config()
        self._set_aside_damaged_tmdb(controller)

        command = self._build_tmserver_command(self.config["tmserver_port"], controller)
        self._launch_tmserver(command)

        # Do not use super() here, as remotetm.TMModel does a bit more than we
        # want in this case.
        BaseTMModel.__init__(self, controller)
        # Whether the local TM leaves each store out, as last heard from it.
        self._excluded = {}
        # Configure… in the sources dialog opens the Local Translation Memory dialog.
        self.configure_func = self.configure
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
            pan_app.note_reset("tmserver_bind")
            self.config["tmserver_bind"] = default
        # Relative to the config folder, not wherever Virtaal was started.
        self.config["tmdb"] = os.path.join(
            pan_app.get_config_dir(), os.path.expanduser(self.config["tmdb"])
        )

    def _set_aside_damaged_tmdb(self, controller):
        """Start a new tm.db if it's damaged, keeping the old one: the
        server can't open it and would give no suggestions."""
        kept = shareddb.set_aside_if_damaged(self.config["tmdb"])
        if kept is not None:
            controller.main_controller.view.show_tm_recovery_notice(kept)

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
        if not getattr(controller, "abstract_placeables", True):
            command.append("--raw-quality")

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
        queries, save, calls = self._held_queries, self._held_save, self._held_calls
        self._held_queries = self._held_save = None
        self._held_calls = ()
        if url is None:
            logging.warning("The local TM server didn't start")
            for _send, fail in calls:
                fail()
            return False
        from virtaal.support import tmclient

        self.tmclient = tmclient.TMClient(url, token)
        if save is not None:
            self._sync(*save)
        for query_str in queries or ():
            self._request(query_str)
        for send, _fail in calls:
            send()
        return False

    def _when_ready(self, send, fail):
        """send() now, or once the server listens if it is starting;
        fail() if it never does."""
        if self.tmclient is not None:
            send()
        elif self._held_queries is not None:
            self._held_calls = [*self._held_calls, (send, fail)]
        else:
            fail()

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

    def configure(self, parent):
        from ..localtmdialog import LocalTMDialog

        LocalTMDialog(self, parent).show()

    def push_store(self, store_controller, on_done=None):
        """Sync the saved file into the local TM, then C{on_done()} once
        the server has taken it, even if a later save takes this one's
        place."""
        if on_done is not None:
            if self._after_sync is None:
                self._after_sync = {}
            self._after_sync.setdefault(store_key(store_controller), []).append(on_done)
        if self.tmclient is not None:
            self._sync(*_saved_units(store_controller))
        elif self._held_queries is not None:
            # Read now: the file may have closed by the time the server listens (#5470).
            self._held_save = _saved_units(store_controller)

    def _sync(self, key, units):
        """Sync the saved file's C{units} into the local TM: a changed unit
        replaces its earlier target and a unit no longer translated drops
        out. The server leaves a file excluded from the TM alone."""
        if self._excluded.get(key):
            return
        source_lang, target_lang = self.source_lang, self.target_lang

        def send():
            path, member = key
            request = self.tmclient.add_store(
                path,
                {'units': units, 'replace': True, 'member': member},
                source_lang,
                target_lang,
            )
            self.forget_cached()
            for on_done in (self._after_sync or {}).pop(key, ()):
                if request is not None:
                    request.connect('http-success', lambda *_args, f=on_done: f())
            return request

        self._one_at_a_time(key, send, latest_only=True)

    def _one_at_a_time(self, key, send, latest_only=False):
        """Run C{send()}, which returns a request for the store at C{key}
        (or None), once no other request for that store is under way: the
        server could apply two out of order. With C{latest_only} it takes
        the place of a waiting one sent the same way (an earlier save)."""
        if self._syncing is None:
            self._syncing = {}
        if key not in self._syncing:
            self._syncing[key] = []
            self._send_next(key, send)
            return
        waiting = self._syncing[key]
        if latest_only:
            waiting[:] = [w for w in waiting if not w[1]]
        waiting.append((send, latest_only))

    def _send_next(self, key, send):
        def done(*_args):
            waiting = self._syncing[key]
            if waiting:
                self._send_next(key, waiting.pop(0)[0])
            else:
                del self._syncing[key]

        request = send()
        if request is None:
            done()
            return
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

    def import_file(self, path, on_done, on_error):
        """Import the translation file at C{path} into the local TM, as a
        store of its own keyed by its real path, without opening it.

        The server reads the file, filing each unit under the file's own
        languages where the format has them, else under the current pair.
        C{on_done(path, added, skipped)} runs with the number of
        translations the TM didn't have yet and of rows it couldn't read,
        C{on_error(path)} if the file can't be read or imported."""
        path = os.path.realpath(path)
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError as e:
            logging.warning("Can't import %s into the local TM: %s", path, e)
            on_error(path)
            return
        # An empty body would make curl read the upload from stdin.
        if not data:
            on_error(path)
            return
        langs = self.source_lang, self.target_lang
        self._when_ready(
            lambda: self._one_at_a_time(
                (path, ''), lambda: self._import_data(path, data, *langs, on_done, on_error)
            ),
            lambda: on_error(path),
        )

    def _import_data(self, path, data, source_lang, target_lang, on_done, on_error):
        request = self.tmclient.import_file(path, data, source_lang, target_lang)
        if request is None:
            on_error(path)
            return None

        def on_success(reply):
            try:
                counts = json.loads(reply)
            except ValueError:
                counts = None
            if not isinstance(counts, dict):
                on_error(path)
                return
            self.forget_cached()
            added = counts.get('added', 0) + counts.get('replaced', 0)
            on_done(path, added, counts.get('skipped', 0))

        _on_reply(request, on_success, lambda: on_error(path), "import %s" % path)
        return request

    def list_stores(self, on_done, on_error):
        """C{on_done(stores)} with every store in the local TM, each with
        its path, kind, whether its file still exists and its unit counts
        per language pair; C{on_error()} if the server doesn't say."""
        self._when_ready(lambda: self._list_stores(on_done, on_error), on_error)

    def _list_stores(self, on_done, on_error):
        request = self.tmclient.list_stores()
        if request is None:
            on_error()
            return

        def on_success(reply):
            try:
                stores = json.loads(reply)
            except ValueError:
                stores = None
            if not isinstance(stores, list):
                on_error()
                return
            on_done(stores)

        _on_reply(request, on_success, on_error, "list its stores")

    def remove_store(self, path, member, source_lang, target_lang, on_done, on_error):
        """Remove what the store at C{path} (C{member} of a bundle) added
        for this language pair, keeping translations another store also
        holds. C{on_done(removed)} with how many it held, C{on_error()} if
        it can't be removed."""
        self._when_ready(
            lambda: self._remove_store(path, member, source_lang, target_lang, on_done, on_error),
            on_error,
        )

    def _remove_store(self, path, member, source_lang, target_lang, on_done, on_error):
        request = self.tmclient.remove_store(path, source_lang, target_lang, member)
        if request is None:
            on_error()
            return

        def on_success(reply):
            try:
                removed = json.loads(reply)['removed']
            except (ValueError, KeyError, TypeError):
                on_error()
                return
            self.forget_cached()
            on_done(removed)

        _on_reply(request, on_success, on_error, "remove %s" % path)

    def store_status(self, store_controller, on_done, on_error):
        """C{on_done(excluded, units)} for the open file: whether the local
        TM leaves it out, and how many translations it added, in every
        language pair, as excluding it removes them all; C{on_error()} if
        the server doesn't say."""
        # The file's key now: it may have closed by the time the server
        # listens (#5470).
        key = store_key(store_controller)
        self._when_ready(lambda: self._store_status(key, on_done, on_error), on_error)

    def _store_status(self, key, on_done, on_error):
        path, member = key
        request = self.tmclient.store_info(path, self.source_lang, self.target_lang, member)
        if request is None:
            on_error()
            return

        def on_success(reply):
            try:
                stats = json.loads(reply)
                excluded, units = bool(stats['exclude']), int(stats['all_units'])
            except (ValueError, KeyError, TypeError):
                on_error()
                return
            self._excluded[key] = excluded
            on_done(excluded, units)

        def on_client_error(_request, status):
            # A file never saved or imported isn't in the TM yet.
            if status == 404:
                self._excluded[key] = False
                on_done(False, 0)

        request.connect('http-client-error', on_client_error)
        # Asked on its own, not by the user: a failure only matters to them
        # when they change the setting, which says so.
        _on_reply(
            request,
            on_success,
            on_error,
            "look up %s" % path,
            ignore_status=(404,),
            log=logging.debug,
        )

    def set_exclude(self, store_controller, exclude, on_done, on_error):
        """Keep the open file out of the local TM from now on, removing
        what it added, or let its next save add it again. C{on_done()}
        once the TM has it, C{on_error()} if it couldn't be changed."""
        key = store_key(store_controller)
        self._when_ready(lambda: self._set_exclude(key, exclude, on_done, on_error), on_error)

    def _set_exclude(self, key, exclude, on_done, on_error):
        path, member = key
        request = self.tmclient.set_exclude(
            path, exclude, self.source_lang, self.target_lang, member
        )
        if request is None:
            on_error()
            return

        def on_success(_reply):
            self._excluded[key] = bool(exclude)
            if exclude:
                self.forget_cached()
            on_done()

        _on_reply(request, on_success, on_error, "change %s" % path)

    def export_tmx(self, source_lang, target_lang, on_done, on_error, path=None, member=''):
        """C{on_done(data)} with the TMX bytes of this language pair's
        entries, only the store at C{path}'s if given; C{on_error()} if
        the server can't give them."""
        self._when_ready(
            lambda: self._export_tmx(source_lang, target_lang, on_done, on_error, path, member),
            on_error,
        )

    def _export_tmx(self, source_lang, target_lang, on_done, on_error, path, member):
        request = self.tmclient.export_tmx(source_lang, target_lang, path, member)
        if request is None:
            on_error()
            return
        _on_reply(request, on_done, on_error, "export")

    def forget_cached(self):
        """Drop the answers looked up or preloaded so far, and those still
        on their way."""
        self.cache = {}
        self._generation += 1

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

                # Reaped since poll() by _wait_for_tmserver's wait().
                try:
                    os.kill(self.tmserver.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                else:
                    logging.debug("killing tmserver with pid %d" % self.tmserver.pid)
        self.tmserver = None


def _on_reply(request, on_success, on_error, action, ignore_status=(), log=logging.warning):
    """Call C{on_success(reply)} when C{request} succeeds, else
    C{on_error()}, except for an HTTP status in C{ignore_status}."""

    def on_failure(_request, reason):
        if reason in ignore_status:
            return
        log("The local TM couldn't %s: %s", action, reason)
        on_error()

    request.connect('http-success', lambda _request, reply: on_success(reply))
    for signal in ('http-redirect', 'http-client-error', 'http-server-error', 'http-failed'):
        request.connect(signal, on_failure)


def _unit_dict(unit):
    """What the local TM keeps of unit: its text, and its inline codes."""
    unit_dict = {**remotetm.unit2dict(unit), 'key': unit.getid()}
    source_markup, target_markup = inlinecodes.unit_markup(unit)
    if source_markup is not None:
        unit_dict['source_markup'] = source_markup
        unit_dict['target_markup'] = target_markup
    return unit_dict


def _saved_units(store_controller):
    """The open file's key and its translated units, as the local TM
    takes them."""
    units = store_controller.store.get_units()
    return store_key(store_controller), [_unit_dict(u) for u in units if u.istranslated()]


def store_key(store_controller):
    """The open file's store in the local TM: its real path, and for a
    bundle the bundle's with the file's path inside it."""
    bundle = store_controller.get_bundle_filename()
    filename = store_controller.store.get_filename()
    if bundle:
        return os.path.realpath(bundle), store_controller.project.get_proj_filename(filename)
    return os.path.realpath(filename), ''
