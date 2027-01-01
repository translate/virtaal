#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import signal
import sys
from types import ModuleType, SimpleNamespace

import pytest
from gi.repository import GLib

from virtaal.common import pan_app
from virtaal.common.platform import platform
from virtaal.main import Virtaal, _Deferer, _resolve_startup_path

# _resolve_startup_path() #


def test_resolve_startup_path_leaves_a_plain_path_untouched():
    assert _resolve_startup_path('some.po') == 'some.po'


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file URI')
def test_resolve_startup_path_decodes_a_posix_file_uri():
    assert _resolve_startup_path('file:///home/user/af.po') == '/home/user/af.po'
    assert _resolve_startup_path('file:///tmp/50%25%20done.po') == '/tmp/50% done.po'


def test_resolve_startup_path_never_unquotes_a_plain_path():
    assert _resolve_startup_path('50%25%20done.po') == '50%25%20done.po'


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows file URI')
def test_resolve_startup_path_decodes_a_windows_file_uri():
    assert _resolve_startup_path('file:///C:/translations/af.po') == r'C:\translations\af.po'


def _deferer(monkeypatch):
    monkeypatch.setattr(_Deferer, '_todo', [])
    return _Deferer()


def test_defer_schedules_idle_add_only_once_for_the_first_job(monkeypatch):
    defer = _deferer(monkeypatch)
    scheduled = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, priority=None: scheduled.append(func))

    defer(lambda: None)
    defer(lambda: None)

    assert len(scheduled) == 1


def test_defer_runs_queued_jobs_in_order(monkeypatch):
    defer = _deferer(monkeypatch)
    scheduled = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, priority=None: scheduled.append(func))
    ran = []

    defer(ran.append, 'first')
    defer(ran.append, 'second')
    next_job = scheduled[0]

    still_more = next_job()
    assert ran == ['first']
    assert still_more is True

    still_more = next_job()
    assert ran == ['first', 'second']
    assert still_more is False


def test_next_job_tolerates_being_called_with_an_already_empty_queue(monkeypatch):
    # Documented edge case: a previous next_job() call can be the last
    # one queued in the event loop even though the job it ran added
    # more work - a second, now-redundant next_job() may still fire.
    defer = _deferer(monkeypatch)
    scheduled = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, priority=None: scheduled.append(func))
    defer(lambda: None)
    next_job = scheduled[0]
    next_job()  # drains the only job

    assert next_job() is False  # must not raise IndexError


def test_a_job_that_defers_more_work_schedules_a_fresh_idle_source(monkeypatch):
    defer = _deferer(monkeypatch)
    scheduled = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, priority=None: scheduled.append(func))
    ran = []

    def first_job():
        ran.append('first')
        # The queue is empty at this exact point (this job was already
        # popped) - defer() here must schedule a new idle source rather
        # than assume one is still pending.
        defer(ran.append, 'second')

    defer(first_job)
    scheduled[0]()

    assert len(scheduled) == 2
    scheduled[1]()
    assert ran == ['first', 'second']


def test_next_job_calls_on_drained_after_the_last_job(monkeypatch):
    defer = _deferer(monkeypatch)
    scheduled = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, priority=None: scheduled.append(func))
    drained = []
    defer.on_drained = lambda: drained.append(True)
    defer(lambda: None)
    defer(lambda: None)

    scheduled[0]()
    assert drained == []
    scheduled[0]()
    assert drained == [True]


# Virtaal._arm_startup_exit() #


class _FakeWindow:
    def __init__(self):
        self.handlers = {}

    def connect(self, signal_name, func):
        self.handlers[signal_name] = func
        return 7

    def disconnect(self, handler_id):
        assert handler_id == 7
        self.handlers.clear()


def _startup_exit_virtaal(monkeypatch, pending_jobs=()):
    from gi.repository import Gtk

    v = Virtaal.__new__(Virtaal)
    v.defer = _deferer(monkeypatch)
    v.defer._todo.extend(pending_jobs)
    calls = []
    v.main_controller = SimpleNamespace(
        plugin_controller=SimpleNamespace(shutdown=lambda: calls.append('shutdown')),
        view=SimpleNamespace(main_window=_FakeWindow()),
    )
    monkeypatch.setattr(Gtk, 'main_quit', lambda: calls.append('main_quit'))
    scheduled = []
    monkeypatch.setattr(
        GLib, 'idle_add', lambda func, priority=None: scheduled.append((func, priority))
    )
    return v, calls, scheduled


def test_startup_exit_does_nothing_without_a_stage(monkeypatch):
    v, calls, scheduled = _startup_exit_virtaal(monkeypatch)
    v._arm_startup_exit('')

    assert v.defer.on_drained is None
    assert v.main_controller.view.main_window.handlers == {}


def test_startup_exit_shown_quits_after_the_first_draw(monkeypatch):
    v, calls, scheduled = _startup_exit_virtaal(monkeypatch, pending_jobs=[(print, ())])
    v._arm_startup_exit('shown')
    window = v.main_controller.view.main_window

    assert window.handlers['draw']() is False
    assert window.handlers == {}  # only the first draw
    ((quit_now, priority),) = scheduled
    assert priority == GLib.PRIORITY_HIGH
    assert quit_now() == GLib.SOURCE_REMOVE
    assert calls == ['shutdown', 'main_quit']


def test_startup_exit_idle_waits_below_the_startup_jobs(monkeypatch):
    v, calls, scheduled = _startup_exit_virtaal(monkeypatch)
    v._arm_startup_exit('idle')

    v.defer.on_drained()
    ((quit_now, priority),) = scheduled
    assert priority > GLib.PRIORITY_LOW
    quit_now()
    assert calls == ['shutdown', 'main_quit']


def test_startup_exit_idle_leaves_newly_queued_jobs_to_run(monkeypatch):
    v, calls, scheduled = _startup_exit_virtaal(monkeypatch)
    v._arm_startup_exit('idle')

    v.defer.on_drained()
    v.defer._todo.append((print, ()))
    scheduled[0][0]()
    assert calls == []


# Virtaal._install_signal_handlers() #


def _fake_glib(unix_signal_add):
    # Replaces the whole GLib binding main.py sees, rather than
    # monkeypatching GLib.unix_signal_add directly - PyGObject flags
    # that symbol deprecated via a __getattr__ override that warns on
    # any *access*, including monkeypatch's own save-the-old-value
    # read, which would otherwise trip this suite's
    # unlisted-deprecation-warning gate on a pre-existing call this
    # file already makes for real, unrelated to what's under test here.
    return SimpleNamespace(
        PRIORITY_DEFAULT=GLib.PRIORITY_DEFAULT,
        SOURCE_REMOVE=GLib.SOURCE_REMOVE,
        SOURCE_CONTINUE=GLib.SOURCE_CONTINUE,
        unix_signal_add=unix_signal_add,
    )


def test_install_signal_handlers_does_nothing_on_windows(monkeypatch):
    monkeypatch.setattr(platform, 'is_windows', True)
    monkeypatch.setattr(
        'virtaal.main.GLib',
        _fake_glib(unix_signal_add=lambda *a: pytest.fail('must not register a signal on Windows')),
    )
    v = Virtaal.__new__(Virtaal)

    v._install_signal_handlers()  # must not raise


_posix_signals = pytest.mark.skipif(not hasattr(signal, 'SIGHUP'), reason='no SIGHUP on Windows')


@_posix_signals
def test_install_signal_handlers_registers_sigterm_sigint_and_sighup(monkeypatch):
    monkeypatch.setattr(platform, 'is_windows', False)
    monkeypatch.setattr(signal, 'getsignal', lambda sig: signal.SIG_DFL)
    registered = []
    monkeypatch.setattr(
        'virtaal.main.GLib',
        _fake_glib(
            unix_signal_add=lambda priority, sig, handler, s: registered.append((sig, handler))
        ),
    )
    v = Virtaal.__new__(Virtaal)

    v._install_signal_handlers()

    assert [sig for sig, handler in registered] == [signal.SIGTERM, signal.SIGINT, signal.SIGHUP]


@_posix_signals
def test_install_signal_handlers_leaves_sighup_ignored_under_nohup(monkeypatch):
    monkeypatch.setattr(platform, 'is_windows', False)
    monkeypatch.setattr(signal, 'getsignal', lambda sig: signal.SIG_IGN)
    registered = []
    monkeypatch.setattr(
        'virtaal.main.GLib',
        _fake_glib(unix_signal_add=lambda priority, sig, handler, s: registered.append(sig)),
    )
    v = Virtaal.__new__(Virtaal)

    v._install_signal_handlers()

    assert registered == [signal.SIGTERM, signal.SIGINT]


def _signal_handler(monkeypatch, modified, copied=True, recovery=False):
    monkeypatch.setattr(platform, 'is_windows', False)
    # SIGHUP is only handled when not ignored, as it is under nohup.
    monkeypatch.setattr(signal, 'getsignal', lambda sig: signal.SIG_DFL)
    handlers = {}
    monkeypatch.setattr(
        'virtaal.main.GLib',
        _fake_glib(
            unix_signal_add=lambda priority, sig, handler, s: handlers.setdefault(sig, handler)
        ),
    )
    v = Virtaal.__new__(Virtaal)
    calls = []
    store_controller = SimpleNamespace(
        save_unsaved_copies=lambda: (modified and calls.append('copy')) or copied
    )
    v.main_controller = SimpleNamespace(
        store_controller=store_controller, quit=lambda force=False: calls.append(('quit', force))
    )
    if recovery:
        v.main_controller.recovery_controller = SimpleNamespace(
            end_session=lambda reason: calls.append(('end', reason))
        )
    v._install_signal_handlers()
    return handlers, calls


@_posix_signals
@pytest.mark.parametrize('signame', ['SIGTERM', 'SIGHUP'])
def test_signal_without_unsaved_changes_quits_and_removes_its_own_source(monkeypatch, signame):
    signum = getattr(signal, signame)
    handlers, calls = _signal_handler(monkeypatch, modified=False)

    result = handlers[signum](signum)

    assert calls == [('quit', True)]
    assert result == GLib.SOURCE_REMOVE


@_posix_signals
@pytest.mark.parametrize('signame', ['SIGTERM', 'SIGHUP'])
def test_signal_keeps_a_copy_of_unsaved_changes_then_quits_without_asking(monkeypatch, signame):
    signum = getattr(signal, signame)
    handlers, calls = _signal_handler(monkeypatch, modified=True)

    result = handlers[signum](signum)

    assert calls == ['copy', ('quit', True)]
    assert result == GLib.SOURCE_REMOVE


@_posix_signals
def test_sigterm_asks_when_the_copy_cannot_be_written(monkeypatch):
    handlers, calls = _signal_handler(monkeypatch, modified=True, copied=False)

    result = handlers[signal.SIGTERM](signal.SIGTERM)

    assert calls == ['copy', ('quit', False)]
    assert result == GLib.SOURCE_CONTINUE


@_posix_signals
@pytest.mark.parametrize('modified', [False, True])
def test_ctrl_c_quits_through_the_save_prompt_and_stays_registered(monkeypatch, modified):
    handlers, calls = _signal_handler(monkeypatch, modified=modified)

    result = handlers[signal.SIGINT](signal.SIGINT)

    assert calls == [('quit', False)]
    assert result == GLib.SOURCE_CONTINUE


@_posix_signals
@pytest.mark.parametrize('signame', ['SIGTERM', 'SIGHUP'])
def test_signal_keeps_the_recovery_slot_before_quitting(monkeypatch, signame):
    signum = getattr(signal, signame)
    handlers, calls = _signal_handler(monkeypatch, modified=True, recovery=True)

    handlers[signum](signum)

    # The quit would drop the slot.
    assert calls == ['copy', ('end', 'signal'), ('quit', True)]


@_posix_signals
@pytest.mark.parametrize(
    ('signame', 'copied'), [('SIGINT', True), ('SIGTERM', False)], ids=['ctrl-c', 'no-copy']
)
def test_a_signal_that_asks_leaves_the_recovery_slot_to_the_quit(monkeypatch, signame, copied):
    signum = getattr(signal, signame)
    handlers, calls = _signal_handler(monkeypatch, modified=True, copied=copied, recovery=True)

    handlers[signum](signum)

    assert ('end', 'signal') not in calls


# Virtaal._join_desktop_session() #


class _FakeQuitSignal:
    def __init__(self):
        self.handlers = []

    def connect(self, signal, handler):
        self.handlers.append(handler)

    def emit_quit(self):
        for handler in self.handlers:
            handler(self)


def _joined_session(monkeypatch, copied=True, windows=False):
    """A Virtaal on Linux registered with a fake session manager."""
    monkeypatch.setattr(platform, 'is_windows', windows)
    monkeypatch.setattr(platform, 'is_mac', False)
    clients = []

    class _FakeSessionClient:
        unregistered = False

        @classmethod
        def register(cls, app_id, on_query_end, on_end, on_cancel):
            client = cls()
            client.app_id = app_id
            client.callbacks = (on_query_end, on_end, on_cancel)
            clients.append(client)
            return client

        def unregister(self):
            self.unregistered = True

    monkeypatch.setattr('virtaal.support.sessionclient.SessionClient', _FakeSessionClient)
    idle = []
    monkeypatch.setattr(
        'virtaal.main.GLib', SimpleNamespace(idle_add=idle.append, SOURCE_REMOVE=False)
    )
    calls = []
    v = Virtaal.__new__(Virtaal)
    v.main_controller = _FakeQuitSignal()
    v.main_controller.quit = lambda force=False: calls.append(('quit', force))
    v.main_controller.store_controller = SimpleNamespace(
        save_unsaved_copies=lambda: calls.append('copy') or copied
    )
    v.main_controller.recovery_controller = SimpleNamespace(
        end_session=lambda reason: calls.append(('end', reason)),
        cancel_end_session=lambda: calls.append('cancel'),
    )
    v._join_desktop_session()
    return v, clients, calls, idle


def test_join_desktop_session_leaves_macos_to_its_quit_handler(monkeypatch):
    monkeypatch.setattr(platform, 'is_windows', False)
    monkeypatch.setattr(platform, 'is_mac', True)
    monkeypatch.setattr(
        'virtaal.support.sessionclient.SessionClient.register',
        lambda *args: pytest.fail('must not register'),
    )

    Virtaal.__new__(Virtaal)._join_desktop_session()


def test_on_windows_the_session_end_quits_before_the_window_procedure_returns(monkeypatch):
    windows = []

    class _FakeSessionWindow:
        unregistered = False

        @classmethod
        def create(cls, on_query_end, on_end, on_cancel):
            window = cls()
            window.callbacks = (on_query_end, on_end, on_cancel)
            windows.append(window)
            return window

        def unregister(self):
            self.unregistered = True

    monkeypatch.setattr('virtaal.support.winsession.SessionWindow', _FakeSessionWindow)
    monkeypatch.setattr(
        'virtaal.support.sessionclient.SessionClient.register',
        lambda *args: pytest.fail('no GNOME session manager on Windows'),
    )
    _v, _clients, calls, idle = _joined_session(monkeypatch, windows=True)
    [window] = windows

    window.callbacks[0]()
    window.callbacks[1]()

    # Not on an idle: Windows may end the process once WM_ENDSESSION returns.
    assert idle == []
    assert calls == ['copy', ('end', 'os-shutdown'), ('quit', True)]
    _v.main_controller.emit_quit()
    assert not window.unregistered


def test_on_windows_a_quit_the_user_asked_for_closes_the_window(monkeypatch):
    windows = []

    class _FakeSessionWindow:
        unregistered = False

        @classmethod
        def create(cls, *callbacks):
            windows.append(cls())
            return windows[-1]

        def unregister(self):
            self.unregistered = True

    monkeypatch.setattr('virtaal.support.winsession.SessionWindow', _FakeSessionWindow)
    v, _clients, _calls, _idle = _joined_session(monkeypatch, windows=True)

    v.main_controller.emit_quit()

    assert windows[0].unregistered


def test_a_queried_logout_keeps_the_work_once(monkeypatch):
    _v, [client], calls, _idle = _joined_session(monkeypatch)
    on_query_end, _on_end, _on_cancel = client.callbacks

    on_query_end()
    on_query_end()

    assert client.app_id == 'io.github.translate.Virtaal'
    assert calls == ['copy', ('end', 'os-shutdown')]


def test_a_failed_copy_still_keeps_the_recovery_slot(monkeypatch):
    _v, [client], calls, _idle = _joined_session(monkeypatch, copied=False)

    client.callbacks[0]()

    assert calls == ['copy', ('end', 'os-shutdown')]


def test_the_session_end_quits_without_asking(monkeypatch):
    _v, [client], calls, idle = _joined_session(monkeypatch)

    client.callbacks[0]()
    client.callbacks[1]()
    [quit_now] = idle
    quit_now()

    assert calls == ['copy', ('end', 'os-shutdown'), ('quit', True)]


def test_a_stop_with_no_query_first_still_keeps_the_work(monkeypatch):
    _v, [client], calls, idle = _joined_session(monkeypatch)

    client.callbacks[1]()
    idle[0]()

    assert calls == ['copy', ('end', 'os-shutdown'), ('quit', True)]


def test_a_cancelled_logout_goes_back_to_normal(monkeypatch):
    _v, [client], calls, _idle = _joined_session(monkeypatch)
    on_query_end, _on_end, on_cancel = client.callbacks

    on_query_end()
    on_cancel()
    on_query_end()

    assert calls == ['copy', ('end', 'os-shutdown'), 'cancel', 'copy', ('end', 'os-shutdown')]


def test_a_quit_the_user_asked_for_leaves_the_session(monkeypatch):
    v, [client], _calls, _idle = _joined_session(monkeypatch)

    v.main_controller.emit_quit()

    assert client.unregistered


def test_a_quit_at_logout_stays_registered_to_the_end(monkeypatch):
    v, [client], _calls, _idle = _joined_session(monkeypatch)

    client.callbacks[0]()
    v.main_controller.emit_quit()

    assert not client.unregistered


# Virtaal._open_with_file() / ._open_with_welcome() #


def test_open_with_file_constructs_controllers_in_order_and_opens_the_file(monkeypatch):
    calls = []
    monkeypatch.setattr(
        'virtaal.controllers.unitcontroller.UnitController', lambda sc: calls.append(('unit', sc))
    )
    monkeypatch.setattr(
        'virtaal.controllers.modecontroller.ModeController', lambda mc: calls.append(('mode', mc))
    )
    monkeypatch.setattr(
        'virtaal.controllers.langcontroller.LanguageController',
        lambda mc: calls.append(('lang', mc)),
    )
    monkeypatch.setattr(
        'virtaal.controllers.placeablescontroller.PlaceablesController',
        lambda mc: calls.append(('placeables', mc)),
    )
    v = Virtaal.__new__(Virtaal)
    v.main_controller = SimpleNamespace(
        store_controller='store-controller',
        open_file=lambda f: calls.append(('open', f)) or 'opened',
    )

    result = v._open_with_file('some.po')

    assert calls == [
        ('unit', 'store-controller'),
        ('mode', v.main_controller),
        ('lang', v.main_controller),
        ('placeables', v.main_controller),
        ('open', 'some.po'),
    ]
    assert result == 'opened'


# Virtaal._open_startup_file() #


class _FakeRecovery:
    def __init__(self, calls, resume_file=None):
        self.calls = calls
        self.resume_file = resume_file

    def choose_startup_file(self, startupfile, wanted=None):
        self.calls.append(('choose', startupfile, wanted))
        return self.resume_file or startupfile

    def show_startup_notices(self):
        self.calls.append('notices')

    def startup_file_opened(self, opened):
        self.calls.append(('resume', opened))


def test_open_startup_file_hides_the_loading_notice_and_defers_load_extras_on_success():
    v = Virtaal.__new__(Virtaal)
    v._open_with_file = lambda filename: True
    calls = []
    v.main_controller = SimpleNamespace(
        welcomescreen_controller=SimpleNamespace(activate=lambda: calls.append('activated')),
        recovery_controller=_FakeRecovery(calls),
        view=SimpleNamespace(
            hide_loading_notice=lambda: calls.append('hidden'),
            show_progress=lambda msg: calls.append(('progress', msg)),
            show_startup_open_failure_notice=lambda f, r: calls.append(('shown', f, r)),
        ),
    )
    deferred = []
    v.defer = lambda func, *args: deferred.append((func, args))

    v._open_startup_file('/files/some.po')

    # No welcome screen re-activation and no failure notice on success.
    # Progress stays up while the plugins load and process the file.
    assert calls == ['hidden', ('resume', True), ('progress', "Loading 'some.po'…")]
    assert deferred == [(v._load_extras, ())]


def test_open_startup_file_keeps_the_loading_notice_up_while_the_file_loads():
    # The load repaints the window before it blocks (MainView.busy()).
    v = Virtaal.__new__(Virtaal)
    calls = []
    v._open_with_file = lambda filename: calls.append('opened') or True
    v.main_controller = SimpleNamespace(
        recovery_controller=_FakeRecovery([]),
        view=SimpleNamespace(
            hide_loading_notice=lambda: calls.append('hidden'), show_progress=lambda msg: None
        ),
    )
    v.defer = lambda func, *args: None

    v._open_startup_file('some.po')

    assert calls == ['opened', 'hidden']


def test_open_startup_file_shows_the_welcome_screen_and_failure_notice_with_the_reason_on_failure():
    v = Virtaal.__new__(Virtaal)
    v._open_with_file = lambda filename: False
    calls = []
    connected = []
    v.main_controller = SimpleNamespace(
        last_open_error='The file does not exist.',
        welcomescreen_controller=SimpleNamespace(activate=lambda: calls.append('activated')),
        recovery_controller=_FakeRecovery(calls),
        store_controller=SimpleNamespace(
            connect=lambda signal, handler: connected.append((signal, handler))
        ),
        view=SimpleNamespace(
            hide_loading_notice=lambda: calls.append('hidden'),
            show_startup_open_failure_notice=lambda f, r: calls.append(('shown', f, r)),
            hide_startup_open_failure_notice=lambda: calls.append('hidden-on-next-open'),
        ),
    )
    deferred = []
    v.defer = lambda func, *args: deferred.append((func, args))

    v._open_startup_file('missing.po')

    assert calls == [
        'hidden',
        ('resume', False),
        'activated',
        ('shown', 'missing.po', 'The file does not exist.'),
    ]
    assert deferred == [(v._load_extras, ())]
    # A later successful open clears the notice instead of leaving it as
    # a stale reminder about a file the user has since moved past.
    assert [signal for signal, _handler in connected] == ['store-loaded']
    connected[0][1]()
    assert calls[-1] == 'hidden-on-next-open'


def test_open_with_welcome_builds_each_controller_in_its_own_job(monkeypatch):
    # Fake modules: each controller is imported only when its job runs.
    events = []

    def fake_module(module, name):
        def __getattr__(attr):
            if attr != name:
                raise AttributeError(attr)  # The import system's own probes.
            events.append(('import', name))
            return lambda arg: events.append(('build', name, arg))

        fake = ModuleType('virtaal.controllers.' + module)
        fake.__getattr__ = __getattr__
        monkeypatch.setitem(sys.modules, fake.__name__, fake)

    names = (
        ('unitcontroller', 'UnitController'),
        ('modecontroller', 'ModeController'),
        ('langcontroller', 'LanguageController'),
        ('placeablescontroller', 'PlaceablesController'),
    )
    for module, name in names:
        fake_module(module, name)
    v = Virtaal.__new__(Virtaal)
    jobs = []
    v.defer = lambda func, *args: jobs.append((func, args))
    v.main_controller = SimpleNamespace(store_controller='store controller')

    v._open_with_welcome()
    assert events == []
    for func, args in jobs[:4]:
        func(*args)

    args = {'UnitController': 'store controller'}
    assert events == [
        event
        for _module, name in names
        for event in (('import', name), ('build', name, args.get(name, v.main_controller)))
    ]
    assert jobs[4] == (v._load_extras, ())


# Virtaal._load_extras() #


def test_load_extras_defers_the_remaining_controllers_and_config_recovery(monkeypatch):
    monkeypatch.setattr(platform, 'is_frozen', False)
    v = Virtaal.__new__(Virtaal)
    v.main_controller = SimpleNamespace(
        load_plugins='load-plugins', view=SimpleNamespace(hide_progress='hide-progress')
    )
    deferred = []
    v.defer = lambda func, *args: deferred.append((func, args))

    v._load_extras()

    from virtaal.controllers.checkscontroller import ChecksController
    from virtaal.controllers.plugincontroller import PluginController
    from virtaal.controllers.prefscontroller import PreferencesController
    from virtaal.controllers.propertiescontroller import PropertiesController
    from virtaal.controllers.undocontroller import UndoController
    from virtaal.support.dictionary_download_watcher import DictionaryDownloadWatcher

    funcs = [f for f, a in deferred]
    assert funcs == [
        ChecksController,
        UndoController,
        PluginController,
        PreferencesController,
        PropertiesController,
        DictionaryDownloadWatcher,
        'load-plugins',
        v._check_for_config_recovery,
        'hide-progress',
    ]


def test_load_extras_also_defers_the_update_check_when_frozen(monkeypatch):
    monkeypatch.setattr(platform, 'is_frozen', True)
    v = Virtaal.__new__(Virtaal)
    v.main_controller = SimpleNamespace(
        load_plugins=lambda: None, view=SimpleNamespace(hide_progress='hide-progress')
    )
    deferred = []
    v.defer = lambda func, *args: deferred.append((func, args))

    v._load_extras()

    assert [f for f, a in deferred][-2:] == [v._check_for_update, 'hide-progress']


# Virtaal._check_for_config_recovery() / ._check_for_update() #


def test_check_for_config_recovery_shows_the_notice_when_a_backup_exists(monkeypatch):
    monkeypatch.setattr(pan_app.settings, 'config_recovery_backup', '/tmp/backup.ini')
    v = Virtaal.__new__(Virtaal)
    shown = []
    v.main_controller = SimpleNamespace(
        view=SimpleNamespace(show_config_recovery_notice=shown.append)
    )

    v._check_for_config_recovery()

    assert shown == ['/tmp/backup.ini']


def test_check_for_config_recovery_lists_the_settings_it_reset(monkeypatch):
    # #4358
    monkeypatch.setattr(pan_app.settings, 'config_recovery_backup', '')
    monkeypatch.setattr(pan_app, 'reset_settings', ['windowwidth', 'min_quality'])
    v = Virtaal.__new__(Virtaal)
    shown = []
    v.main_controller = SimpleNamespace(view=SimpleNamespace(show_info_notice=shown.append))

    v._check_for_config_recovery()

    assert shown == [
        'Some settings were invalid, so Virtaal used their defaults instead: windowwidth, min_quality'
    ]


def test_check_for_config_recovery_also_lists_the_settings_it_reset(monkeypatch):
    # The other files' settings, such as tm.ini's, are still read.
    monkeypatch.setattr(pan_app.settings, 'config_recovery_backup', '/tmp/backup.ini')
    monkeypatch.setattr(pan_app, 'reset_settings', ['min_quality'])
    v = Virtaal.__new__(Virtaal)
    shown = []
    v.main_controller = SimpleNamespace(
        view=SimpleNamespace(
            show_config_recovery_notice=shown.append, show_info_notice=shown.append
        )
    )

    v._check_for_config_recovery()

    assert shown == [
        '/tmp/backup.ini',
        'Some settings were invalid, so Virtaal used their defaults instead: min_quality',
    ]


def test_check_for_config_recovery_does_nothing_without_a_backup(monkeypatch):
    monkeypatch.setattr(pan_app.settings, 'config_recovery_backup', '')
    v = Virtaal.__new__(Virtaal)
    v.main_controller = SimpleNamespace(
        view=SimpleNamespace(
            show_config_recovery_notice=lambda p: pytest.fail('must not show without a backup')
        )
    )

    v._check_for_config_recovery()


def test_check_for_update_runs_the_update_checker(monkeypatch):
    calls = []

    class _FakeUpdateChecker:
        def __init__(self, ver, callback, ignored_version=''):
            calls.append(('init', ver, callback, ignored_version))

        def check(self):
            calls.append('checked')

    monkeypatch.setattr('virtaal.support.update_check.UpdateChecker', _FakeUpdateChecker)
    monkeypatch.setitem(pan_app.settings.general, 'ignored_update_version', '1.1.0-beta1')
    v = Virtaal.__new__(Virtaal)
    v.main_controller = SimpleNamespace(
        view=SimpleNamespace(show_update_notice='show-update-notice')
    )

    v._check_for_update()

    assert calls[0][2:] == ('show-update-notice', '1.1.0-beta1')
    assert calls[1] == 'checked'


# Virtaal.run() #


def test_run_runs_and_destroys_the_main_controller():
    v = Virtaal.__new__(Virtaal)
    calls = []
    v.main_controller = SimpleNamespace(
        run=lambda: calls.append('run'), destroy=lambda: calls.append('destroy')
    )

    v.run()

    assert calls == ['run', 'destroy']
    assert not hasattr(v, 'main_controller')


def _virtaal_for_relaunch(monkeypatch, relaunch_on_exit, filename='/files/x.po'):
    from virtaal.support import relaunch

    v = Virtaal.__new__(Virtaal)
    calls = []
    v.main_controller = SimpleNamespace(
        run=lambda: calls.append('run'),
        destroy=lambda: calls.append('destroy'),
        relaunch_on_exit=relaunch_on_exit,
        get_store=lambda: SimpleNamespace(get_filename=lambda: filename),
        store_controller=SimpleNamespace(project=None),
    )
    monkeypatch.setattr(relaunch, 'relaunch', lambda f: calls.append(('relaunch', f)))
    return v, calls


def test_run_relaunches_once_after_the_main_loop_and_teardown(monkeypatch):
    v, calls = _virtaal_for_relaunch(monkeypatch, True)

    v.run()

    assert calls == ['run', 'destroy', ('relaunch', '/files/x.po')]


def test_run_does_not_relaunch_after_a_plain_quit(monkeypatch):
    v, calls = _virtaal_for_relaunch(monkeypatch, False)

    v.run()

    assert calls == ['run', 'destroy']


def test_open_filename_reopens_a_bundle_by_its_zip():
    from virtaal.main import _open_filename

    controller = SimpleNamespace(
        get_store=lambda: SimpleNamespace(get_filename=lambda: '/tmp/extracted/a.xlf'),
        store_controller=SimpleNamespace(
            project=SimpleNamespace(store=SimpleNamespace(zip=SimpleNamespace(filename='/b.zip')))
        ),
    )

    assert _open_filename(controller) == '/b.zip'


def test_open_filename_is_none_without_an_open_file():
    from virtaal.main import _open_filename

    assert _open_filename(SimpleNamespace(get_store=lambda: None)) is None


# Virtaal.__init__() #


class _FakeDeferer:
    def __init__(self):
        self.calls = []

    def __call__(self, func, *args):
        self.calls.append((func, args))


def _stub_virtaal_construction(monkeypatch, startupfile_exists=True, resume_file=None):
    import virtaal.main as main_module

    monkeypatch.setattr('virtaal.support.crash_dialog.install', lambda: None)
    monkeypatch.setattr('gc.disable', lambda: None)
    monkeypatch.setattr(Virtaal, '_install_signal_handlers', lambda self: None)
    monkeypatch.setattr(Virtaal, '_join_desktop_session', lambda self: None)
    monkeypatch.setattr(main_module, '_Deferer', _FakeDeferer)
    monkeypatch.setattr('os.path.exists', lambda path: startupfile_exists)

    loading_notices = []
    failure_notices = []
    store_controller = SimpleNamespace()
    main_controller = SimpleNamespace(
        store_controller=store_controller,
        view=SimpleNamespace(
            show_loading_notice=lambda f: loading_notices.append(f),
            show_startup_open_failure_notice=lambda f, r: failure_notices.append((f, r)),
        ),
    )
    monkeypatch.setattr(
        'virtaal.controllers.maincontroller.MainController', lambda: main_controller
    )
    monkeypatch.setattr(
        'virtaal.controllers.storecontroller.StoreController', lambda mc: store_controller
    )
    main_controller.recovery_calls = []
    monkeypatch.setattr(
        'virtaal.controllers.recoverycontroller.RecoveryController',
        lambda mc: _FakeRecovery(mc.recovery_calls, resume_file),
    )

    welcome_instances = []

    class _FakeWelcomeScreenController:
        def __init__(self, mc):
            self.main_controller = mc
            self.activated = False
            welcome_instances.append(self)

        def activate(self):
            self.activated = True

    monkeypatch.setattr(
        'virtaal.controllers.welcomescreencontroller.WelcomeScreenController',
        _FakeWelcomeScreenController,
    )

    return (
        main_controller,
        welcome_instances,
        _FakeWelcomeScreenController,
        loading_notices,
        failure_notices,
    )


def test_init_without_a_startupfile_shows_the_welcome_screen_directly(monkeypatch):
    main_controller, welcome_instances, _FakeWSC, loading_notices, failure_notices = (
        _stub_virtaal_construction(monkeypatch)
    )

    v = Virtaal('')

    assert v.main_controller is main_controller
    assert len(welcome_instances) == 1
    assert welcome_instances[0].activated is True
    assert loading_notices == []
    assert v.defer.calls == [(v._open_with_welcome, ())]


def test_init_with_an_existing_startupfile_shows_a_loading_notice_instead_and_defers_the_open(
    monkeypatch,
):
    # WelcomeScreenController is constructed (needed for its
    # 'store-closed' handler later) but left un-activated here -
    # _open_startup_file (tested separately above) decides what to do
    # once the open resolves.
    main_controller, welcome_instances, _FakeWSC, loading_notices, failure_notices = (
        _stub_virtaal_construction(monkeypatch, startupfile_exists=True)
    )

    v = Virtaal('some.po')

    assert len(welcome_instances) == 1
    assert welcome_instances[0].activated is False
    assert loading_notices == ['some.po']
    assert failure_notices == []
    assert v.defer.calls == [(v._open_startup_file, ('some.po',))]


def test_init_with_a_missing_startupfile_skips_the_loading_notice_but_still_defers_the_real_open(
    monkeypatch,
):
    # _open_startup_file still runs unconditionally (tested separately
    # above) - only the loading-notice flash is skipped here.
    main_controller, welcome_instances, _FakeWSC, loading_notices, failure_notices = (
        _stub_virtaal_construction(monkeypatch, startupfile_exists=False)
    )

    v = Virtaal('missing.po')

    assert len(welcome_instances) == 1
    assert welcome_instances[0].activated is False
    assert loading_notices == []
    assert failure_notices == []
    assert v.defer.calls == [(v._open_startup_file, ('missing.po',))]


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file URI')
def test_init_with_a_startup_file_uri_opens_its_decoded_path(monkeypatch):
    main_controller, welcome_instances, _FakeWSC, loading_notices, failure_notices = (
        _stub_virtaal_construction(monkeypatch, startupfile_exists=True)
    )

    v = Virtaal('file:///tmp/50%25%20done.po')

    assert loading_notices == ['/tmp/50% done.po']
    assert v.defer.calls == [(v._open_startup_file, ('/tmp/50% done.po',))]


def test_init_resumes_a_recovered_file_instead_of_the_welcome_screen(monkeypatch):
    main_controller, welcome_instances, _FakeWSC, loading_notices, _failures = (
        _stub_virtaal_construction(monkeypatch, resume_file='/files/left.po')
    )

    v = Virtaal('')

    assert welcome_instances[0].activated is False
    assert loading_notices == ['/files/left.po']
    assert v.defer.calls == [(v._open_startup_file, ('/files/left.po',))]
    assert main_controller.recovery_calls == [('choose', '', ''), 'notices']


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file URI')
def test_init_matches_a_file_uri_by_its_path(monkeypatch):
    monkeypatch.setattr(platform, 'is_windows', False)
    main_controller, *_rest = _stub_virtaal_construction(monkeypatch)

    Virtaal('file:///files/some.po')

    assert main_controller.recovery_calls[0] == (
        'choose',
        'file:///files/some.po',
        '/files/some.po',
    )
