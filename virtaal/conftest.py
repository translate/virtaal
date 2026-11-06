"""Fail the test suite on any *new* DeprecationWarning, without ever
raising one mid-test.

A pytest `filterwarnings = ["error::DeprecationWarning"]` rule was
tried and rejected: several deprecated GTK calls fire their warning
from inside a live GTK/PyGObject C call, and turning that into a
raised Python exception mid-call measurably worsens this suite's
pre-existing native segfault flakiness (35% vs 5% crash rate over 40
trials). Instead, warnings are only ever recorded as they happen and
checked once at the very end, so a run that would otherwise pass is
never interrupted mid-test.

Warnings are collected via the `pytest_warning_recorded` hook, not by
assigning `warnings.showwarning` directly - pytest's own warnings
plugin wraps every test phase in `warnings.catch_warnings(record=True)`,
which replaces `showwarning` for the phase's whole duration and so
silently shadows a plain module-level override for as long as any test
is actually running (verified directly: a `showwarning`-based version
of this hook recorded nothing and always exited 0, even for a warning
pytest's own summary showed it had captured).

Known, not-yet-fixed warnings are listed in
devsupport/known-deprecation-warnings.txt (one message prefix per
line, `#`-comments allowed) - remove a line there once its warning is
actually fixed. Anything NOT matching that list fails the run.

A few specific, known-harmless warnings are filtered out entirely via
pyproject.toml's own `filterwarnings` instead of being listed here -
not the same thing as the blanket `error::DeprecationWarning` rule
rejected above. Those never reach this hook at all any more (a
pytest-xdist worker-crash risk, not this file's own concern), so don't
expect them to show up in _seen_messages.
"""

import atexit
import builtins
import errno
import faulthandler
import gc
import gettext
import json
import locale
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import warnings
import weakref
from contextlib import contextmanager
from pathlib import Path

import pytest
from _pytest import runner


def _use_a_scratch_home():
    """Point the home and per-user app and XDG dirs at a scratch directory,
    so the suite never reads or writes the developer's own Virtaal config,
    spelling dictionaries or recent files (#4082). pan_app loads its
    settings from get_config_dir() at import, so this runs before that."""
    home = tempfile.mkdtemp(prefix="virtaal-test-home-")
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    dirs = {
        "HOME": "",
        # expanduser() reads it on Windows.
        "USERPROFILE": "",
        "APPDATA": os.path.join("AppData", "Roaming"),
        "LOCALAPPDATA": os.path.join("AppData", "Local"),
        "XDG_CONFIG_HOME": ".config",
        "XDG_DATA_HOME": os.path.join(".local", "share"),
        "XDG_STATE_HOME": os.path.join(".local", "state"),
        "XDG_CACHE_HOME": ".cache",
    }
    for name, subdir in dirs.items():
        path = os.path.normpath(os.path.join(home, subdir))
        os.makedirs(path, exist_ok=True)
        os.environ[name] = path
    # Windows looks the Desktop folder up under USERPROFILE. Without one,
    # GTK's file chooser passes GLib a NULL path, and the GLib criticals
    # that raises crash a pytest-xdist worker.
    os.makedirs(os.path.join(home, "Desktop"), exist_ok=True)


_use_a_scratch_home()

# Only now: langmodel imports pan_app.
from virtaal.models import langmodel  # noqa: E402
from virtaal.support import statsdb  # noqa: E402

_ALLOWLIST_PATH = (
    Path(__file__).resolve().parent.parent / "devsupport" / "known-deprecation-warnings.txt"
)

_WATCHED_CATEGORIES = (DeprecationWarning, PendingDeprecationWarning)

_seen_messages = set()


def _load_allowlist():
    prefixes = []
    with open(_ALLOWLIST_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                prefixes.append(line)
    return prefixes


def pytest_warning_recorded(warning_message, when, nodeid, location):
    if issubclass(warning_message.category, _WATCHED_CATEGORIES):
        message = str(warning_message.message)
        _seen_messages.add(message)
        path = os.environ.get(_REPORTS_ENV)
        if path:
            # An isolated subprocess hands its warnings back to the
            # parent, which re-records them (see _run_group).
            with open(path, "a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {
                            "warning": message,
                            "category": warning_message.category.__name__,
                            "filename": warning_message.filename,
                            "lineno": warning_message.lineno,
                            "nodeid": nodeid,
                        }
                    )
                    + "\n"
                )


def _is_testscaffolding_subclass(cls):
    # virtaal/test has no __init__.py, so test files import this bare
    # (`from test_scaffolding import TestScaffolding`, pytest's legacy
    # rootdir-relative import mode) while this conftest imports it
    # fully-qualified - two distinct module objects for the same file,
    # so a plain issubclass() against either import silently never
    # matches the other. Compare by name instead.
    return any(
        c.__module__.rsplit(".", 1)[-1] == "test_scaffolding" and c.__name__ == "TestScaffolding"
        for c in cls.__mro__
    )


# Leaked real toplevels crash an xdist worker natively on macOS and
# Linux (no Python traceback); a fresh process per file avoids it.
_ISOLATED_FILES = {"test_popupwidgetbutton.py"}

_CHILD_ENV = "_VIRTAAL_TESTSCAFFOLDING_ISOLATED"
_REPORTS_ENV = "_VIRTAAL_ISOLATED_REPORTS"
_STACKS_ENV = "_VIRTAAL_ISOLATED_STACKS"
# Set by CI; devsupport/testing/stack_watchdog.py reads it.
_STACKS_DIR_ENV = "VIRTAAL_STACKS_DIR"

# Each test in the subprocess has its own pytest-timeout; this bounds
# its start-up and exit too, well inside the CI job's own timeout.
_GROUP_TIMEOUT = 120

_config = None
_stacks_file = None
_isolated_reports = {}


def _isolation_group(item):
    """The tests that share one fresh subprocess: a whole
    TestScaffolding class (setup_class builds its one MainController),
    or a whole _ISOLATED_FILES file. None if the test runs in-process."""
    path = item.nodeid.split("::", 1)[0]
    cls = getattr(item, "cls", None)
    if cls is not None and _is_testscaffolding_subclass(cls):
        return f"{path}::{cls.__name__}"
    if item.path.name in _ISOLATED_FILES:
        return path
    return None


def _child_nodeid(item, group):
    # Under `--dist loadgroup` xdist appends "@<group>" to the nodeid.
    return item.nodeid.removesuffix("@" + group)


def _isolating():
    return sys.platform in ("darwin", "linux") and not os.environ.get(_CHILD_ENV)


def pytest_configure(config):
    global _config, _stacks_file
    _config = config
    # As in virtaal/main.py. The collector runs on whichever thread
    # triggers it, and a GTK window freed off the main thread crashes
    # AppKit on macOS (#4242).
    gc.disable()
    _requeue_only_unfinished_work()
    # PyGObject turns GLib's own warnings into gobject.Warning. The
    # xdist controller rebuilds a worker's warning by looking its class
    # up in its module (pytest-dev/pytest-xdist#404), and gi refuses
    # that for "gobject": INTERNALERROR, worker down.
    from gi.repository import GObject

    GObject.Warning.__module__ = "gi.repository.GObject"
    path = os.environ.get(_STACKS_ENV)
    if not path and os.environ.get(_STACKS_DIR_ENV):
        path = os.path.join(os.environ[_STACKS_DIR_ENV], f"{os.getpid()}.txt")
    if path:
        # Open for the whole run: faulthandler writes to it on SIGUSR1.
        _stacks_file = open(path, "w", encoding="utf-8")  # noqa: SIM115
        faulthandler.register(signal.SIGUSR1, file=_stacks_file, all_threads=True)
    if os.environ.get(_STACKS_DIR_ENV):
        # faulthandler dumps at most 100 threads, which can leave out
        # the main one.
        signal.signal(signal.SIGUSR2, _dump_main_thread)


def _requeue_only_unfinished_work():
    """pytest-xdist 3.8.0 puts a crashed worker's finished groups back
    on the queue too. Its replacement is then sent one with no tests,
    never reports, and is never given more work, so the run hangs
    (#4162, pytest-dev/pytest-xdist#1323, fixed after 3.8.0)."""
    try:
        import xdist
        from xdist.scheduler import loadscope
    except ImportError:
        return
    if tuple(int(part) for part in xdist.__version__.split(".")[:3]) > (3, 8, 0):
        return
    remove_node = loadscope.LoadScopeScheduling.remove_node
    if getattr(remove_node, "_virtaal_requeue_fix", False):
        return

    def remove_unfinished_node(self, node):
        workload = self.assigned_work.get(node, {})
        for scope in [scope for scope, unit in workload.items() if all(unit.values())]:
            del workload[scope]
        return remove_node(self, node)

    remove_unfinished_node._virtaal_requeue_fix = True
    loadscope.LoadScopeScheduling.remove_node = remove_unfinished_node


def _dump_main_thread(signum, frame):
    path = os.path.join(os.environ[_STACKS_DIR_ENV], f"{os.getpid()}-main.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("Main thread (most recent call last):\n")
        f.write("".join(traceback.format_stack(frame)))
        dsession = _config.pluginmanager.getplugin("dsession") if _config else None
        sched = getattr(dsession, "sched", None)
        if sched is not None:
            f.write(_describe_schedule(sched))


def _describe_schedule(sched):
    """Which tests each xdist worker still has, and what is queued."""
    lines = ["xdist scheduler:"]
    for node, work in getattr(sched, "assigned_work", {}).items():
        pending = [nodeid for unit in work.values() for nodeid, done in unit.items() if not done]
        lines.append(f"  {node.gateway.id} shutting_down={node.shutting_down} pending={pending}")
    lines.append(f"  queued: {list(getattr(sched, 'workqueue', {}))}")
    return "\n".join(lines) + "\n"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    if not _isolating():
        return
    for item in items:
        group = _isolation_group(item)
        if group is not None:
            # Keeps a group on one worker under `--dist loadgroup`;
            # the subprocess enforces the per-test timeout itself.
            item.add_marker(pytest.mark.xdist_group(group))
            item.add_marker(pytest.mark.timeout(0))


def pytest_runtest_logreport(report):
    path = os.environ.get(_REPORTS_ENV)
    if path:
        data = _config.hook.pytest_report_to_serializable(config=_config, report=report)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"report": data}) + "\n")


def _make_report(item, when, passed, output=""):
    if passed:
        call = runner.CallInfo.from_call(lambda: None, when)
    else:

        def _raise():
            raise AssertionError("subprocess-isolated run failed (issue #3738):\n" + output)

        call = runner.CallInfo.from_call(_raise, when)
    return runner.pytest_runtest_makereport(item, call)


def _communicate(proc, timeout, stacks_path):
    """The subprocess's output, and whether it outlived `timeout` - if
    so it is killed, and the output ends with every thread's stack."""
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return stdout + stderr, False
    except subprocess.TimeoutExpired:
        pass
    proc.send_signal(signal.SIGUSR1)
    time.sleep(1)
    proc.kill()
    stdout, stderr = proc.communicate()
    stacks = ""
    if os.path.exists(stacks_path):
        with open(stacks_path, encoding="utf-8") as f:
            stacks = f.read()
    return f"Timed out after {timeout}s\n{stdout}{stderr}\nStacks:\n{stacks}", True


def _measured():
    """The arguments that run the subprocess under coverage when this
    run measures it: pytest-cov 7 no longer measures subprocesses. Its
    parallel data file sits beside this process's, and pytest-cov
    combines them. Nothing else the subprocess starts is measured."""
    try:
        import coverage
    except ImportError:
        return []
    cov = coverage.Coverage.current()
    if cov is None:
        return []
    config = cov.config
    args = ["-m", "coverage", "run", "--parallel-mode", "--data-file", config.data_file]
    if config.config_file:
        args += ["--rcfile", config.config_file]
    if config.source:
        args += ["--source", ",".join(config.source)]
    return args


def _run_group(item, group):
    """Run every collected test in `group` in one fresh pytest
    subprocess, storing each test's own reports in _isolated_reports."""
    members = [i for i in item.session.items if _isolation_group(i) == group]
    nodeids = [_child_nodeid(i, group) for i in members]
    # A per-invocation --basetemp, not pytest's shared default
    # (/tmp/pytest-of-<user>/): concurrent xdist workers each spawning
    # their own subprocess otherwise race on that shared root's
    # pytest-current symlink retention/cleanup.
    with tempfile.TemporaryDirectory(prefix="virtaal-testscaffolding-isolated-") as tmp:
        reports_path = os.path.join(tmp, "reports.jsonl")
        stacks_path = os.path.join(tmp, "stacks.txt")
        proc = subprocess.Popen(
            [
                sys.executable,
                *_measured(),
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                os.path.join(tmp, "basetemp"),
                "-q",
                *nodeids,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(Path(__file__).resolve().parent.parent),
            env={
                **os.environ,
                _CHILD_ENV: "1",
                _REPORTS_ENV: reports_path,
                _STACKS_ENV: stacks_path,
            },
        )
        output, timed_out = _communicate(proc, _GROUP_TIMEOUT, stacks_path)
        lines = []
        if os.path.exists(reports_path):
            with open(reports_path, encoding="utf-8") as f:
                lines = [json.loads(line) for line in f]

    by_nodeid = {}
    for line in lines:
        if "warning" in line:
            category = getattr(builtins, line["category"])
            item.ihook.pytest_warning_recorded.call_historic(
                kwargs={
                    "warning_message": warnings.WarningMessage(
                        category(line["warning"]), category, line["filename"], line["lineno"]
                    ),
                    "when": "runtest",
                    "nodeid": line["nodeid"],
                    "location": None,
                }
            )
            continue
        report = item.config.hook.pytest_report_from_serializable(
            config=item.config, data=line["report"]
        )
        if isinstance(report.longrepr, list):
            # A skip's (path, lineno, reason); JSON turned it into a list.
            report.longrepr = tuple(report.longrepr)
        by_nodeid.setdefault(report.nodeid, []).append(report)
    unfinished = False
    for member in members:
        reports = by_nodeid.get(_child_nodeid(member, group), [])
        for report in reports:
            report.nodeid = member.nodeid
        if not any(r.when == "teardown" for r in reports):
            # The subprocess died or hung before this test finished.
            unfinished = True
            reports = [
                _make_report(member, when, when != "call", output)
                for when in ("setup", "call", "teardown")
            ]
        _isolated_reports[member.nodeid] = reports
    if timed_out and not unfinished:
        # Every test passed, so only a warning shows where it hung.
        _warn_hung(item, f"{group}: subprocess hung after its tests finished\n{output}")


def _warn_hung(item, message):
    item.ihook.pytest_warning_recorded.call_historic(
        kwargs={
            "warning_message": warnings.WarningMessage(
                UserWarning(message), UserWarning, __file__, 0
            ),
            "when": "runtest",
            "nodeid": item.nodeid,
            "location": None,
        }
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    """TestScaffolding builds a real MainController(), which on macOS
    engages GtkosxApplication - a documented wrapper around Cocoa's
    NSApplication, itself a process-wide singleton (issue #3738).
    Running two of these in the same process hangs (second
    construction fights the singleton); running them via
    pytest-xdist's normal in-process model or via fork-based isolation
    (pytest-forked) both hit real, unfixable native crashes/hangs.
    On Linux the MainController's leaked window can crash a later
    GTK test on the same xdist worker.
    A genuinely fresh subprocess (re-exec, not fork) has no such
    inherited state, so on macOS and Linux each TestScaffolding class
    - one MainController, as setup_class builds it - runs as its own
    `pytest` child process, as does each _ISOLATED_FILES file. The
    first test of a group runs the whole group; the rest replay its
    stored reports. Windows is unaffected."""
    if not _isolating():
        return None
    group = _isolation_group(item)
    if group is None:
        return None

    ihook = item.ihook
    ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    if item.nodeid not in _isolated_reports:
        _run_group(item, group)
    for report in _isolated_reports.pop(item.nodeid):
        ihook.pytest_runtest_logreport(report=report)
    item.session._setupstate.teardown_exact(nextitem)
    ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True


@pytest.fixture(autouse=True, scope="session")
def _force_english_translations():
    """pan_app installs a real gettext translation at import time,
    keyed off the system locale - tests asserting a literal English
    string would otherwise pass or fail depending on whose machine
    runs them.
    NullTranslations().install() makes _()/ngettext() pass strings
    through unchanged, independent of that.

    langmodel.gettext_lang is a separate translator bound from the
    same locale, via the system's iso_639 catalog, that renders
    LanguageModel(...).name - untouched by the patch above since it
    bypasses the builtin _() entirely."""
    gettext.NullTranslations().install()
    langmodel.gettext_lang = lambda name, code=None: name


@pytest.fixture(autouse=True, scope="session")
def _isolate_stats_cache(tmp_path_factory):
    """Building a StoreModel (several test files) opens
    statsdb.StatsCache's default ~/.translate_toolkit/stats.db - under
    pytest-xdist, concurrent workers hitting that one real, shared file
    race on its delete-and-recreate logic (clear_old_data). Give each
    worker its own file instead."""
    statsdb.StatsCache.defaultfile = str(tmp_path_factory.mktemp("stats") / "stats.db")


@pytest.fixture(autouse=True)
def _no_stats_cache_fill(monkeypatch):
    """Opening a file would otherwise start a child process filling the
    stats cache. test_statsworker.py tests the real one."""
    from virtaal.support import statsworker

    monkeypatch.setattr(statsworker, 'fill_in_background', lambda filename: None)


@pytest.fixture(autouse=True)
def _own_popup_buttons(monkeypatch):
    """PopupWidgetButton.hide_open_popup() looks through every button made
    so far: give each test only its own, not ones earlier tests left
    showing."""
    module = sys.modules.get('virtaal.views.widgets.popupwidgetbutton')
    if module is not None:
        monkeypatch.setattr(module.PopupWidgetButton, '_instances', weakref.WeakSet())


@pytest.fixture(autouse=True)
def _own_reset_settings(monkeypatch):
    """pan_app.reset_settings lists every config value replaced by its
    default: give each test its own, not the names earlier tests' bad
    values left in it."""
    from virtaal.common import pan_app

    monkeypatch.setattr(pan_app, 'reset_settings', [])


@pytest.fixture
def own_the_theme(monkeypatch):
    """For tests that switch gtk-application-prefer-dark-theme: on macOS
    and Windows every MainView polls the system appearance and sets it
    back (#5188)."""
    from virtaal.views.mainview import MainView

    monkeypatch.setattr(MainView, '_apply_appearance', lambda self, detect_is_dark: None)


@pytest.fixture
def c_collation():
    """The C locale's collation, code-point order, whatever the host's."""
    saved = locale.setlocale(locale.LC_COLLATE)
    locale.setlocale(locale.LC_COLLATE, 'C')
    yield
    locale.setlocale(locale.LC_COLLATE, saved)


@pytest.fixture
def strxfrm_fails_on_aring(monkeypatch):
    """locale.strxfrm as macOS has it under a UTF-8 locale: it fails for
    "Å" (#5314), on any host."""
    real = locale.strxfrm

    def strxfrm(text):
        if 'Å' in text:
            raise OSError(errno.EINVAL, 'Invalid argument')
        return real(text)

    monkeypatch.setattr(locale, 'strxfrm', strxfrm)
    # And any `from locale import strxfrm` copy.
    for name, module in list(sys.modules.items()):
        if name.startswith('virtaal.') and vars(module).get('strxfrm') is real:
            monkeypatch.setattr(module, 'strxfrm', strxfrm)


@contextmanager
def destroying_new_windows():
    """Destroy the windows made inside, except GTK's tooltip windows: a
    tooltip keeps a bare pointer to its own, which its next event uses."""
    from gi.repository import Gtk

    before = set(Gtk.Window.list_toplevels())
    try:
        yield
    finally:
        for window in Gtk.Window.list_toplevels():
            if window not in before and type(window).__gtype__.name != 'GtkTooltipWindow':
                window.destroy()


@pytest.fixture
def destroy_new_windows():
    """Destroy the windows a test made. Only for tests with a fresh
    builder cache, whose windows no other test uses. Each leaked
    virtaal.ui build keeps a few MB, enough for xdist workers to be
    OOM-killed in a 2 GB Docker VM (#4555)."""
    with destroying_new_windows():
        yield


@contextmanager
def destroying_ui_windows():
    """Destroy the windows and menus of the builders loaded inside,
    except the shared baseview cache's. Each virtaal.ui load makes 18
    toplevels; left alive, an xdist worker holds over a thousand, and a
    test changing the text direction or theme restyles them all."""
    from gi.repository import Gtk

    from virtaal.views import baseview

    shared = baseview._builders
    built = []
    add_from_file = Gtk.Builder.add_from_file

    def recording_add_from_file(builder, filename):
        built.append(builder)
        return add_from_file(builder, filename)

    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(Gtk.Builder, 'add_from_file', recording_add_from_file)
            yield
    finally:
        cached = {id(builder) for builder in shared.values()}
        for builder in built:
            if id(builder) in cached:
                continue
            for obj in builder.get_objects():
                if isinstance(obj, (Gtk.Window, Gtk.Menu)):
                    obj.destroy()


@pytest.fixture
def destroy_ui_windows():
    """For tests that build virtaal.ui with their own Gtk.Builder."""
    with destroying_ui_windows():
        yield


def pytest_sessionfinish(session, exitstatus):
    allowed_prefixes = _load_allowlist()
    unexpected = [
        message
        for message in _seen_messages
        if not any(message.startswith(prefix) for prefix in allowed_prefixes)
    ]
    if unexpected:
        print("\nUnexpected DeprecationWarning(s) not in the allowlist:")
        for message in sorted(unexpected):
            print(f"  {message}")
        print(f"\nAllowlist: {_ALLOWLIST_PATH}")
        session.exitstatus = 1
