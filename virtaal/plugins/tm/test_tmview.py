#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import Gdk, GLib, GObject, Gtk, Pango

from virtaal.common import GObjectWrapper, pan_app
from virtaal.plugins.tm.tmcontroller import TMController
from virtaal.plugins.tm.tmview import TMView, insert_shortcut_digit

# Each test's own virtaal.ui windows are destroyed after it.
pytestmark = pytest.mark.usefixtures('destroy_ui_windows')


class _FakeTreeview:
    def __init__(self):
        self.selected = []
        self.activated = []

    def get_selection(self):
        return SimpleNamespace(select_iter=lambda itr: self.selected.append(itr))

    def row_activated(self, path, column):
        self.activated.append((path, column))


def _tmview(liststore=None, isvisible=False, active=True, may_show=True, target=None):
    view = TMView.__new__(TMView)
    view.isvisible = isvisible
    view._may_show_tmwindow = may_show
    view._should_show_tmwindow = False
    view._mainwindow_geometry = None
    view._move_settle_id = None
    view._match_menu = Gtk.Menu()
    view._editor = None
    view._editor_allocation = None
    if liststore is None:
        liststore = Gtk.ListStore(GObject.TYPE_PYOBJECT, GObject.TYPE_STRING)
    view.tmwindow = SimpleNamespace(
        liststore=liststore,
        treeview=_FakeTreeview(),
        tvc_match='tvc_match',
        show_all=lambda: None,
        hide=lambda: None,
        update_geometry=lambda widget: None,
        get_child=lambda: SimpleNamespace(show_all=lambda: None),
        realize=lambda: None,
    )
    unit_view = SimpleNamespace(
        focused_target_n=None if target is None else 0, targets=[target], _widgets={}
    )
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(unit_controller=SimpleNamespace(view=unit_view))
    )
    view.mnu_suggestions = SimpleNamespace(get_active=lambda: active)
    view.summoned = False
    return view


def _process_events():
    while Gtk.events_pending():
        Gtk.main_iteration()


# select_match_index(): Ctrl+n shortcut navigation into the TM list


def test_select_match_index_does_nothing_when_the_window_is_not_visible():
    view = _tmview(isvisible=False)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])

    view.select_match_index(1)

    assert view.tmwindow.treeview.selected == []


def test_select_match_index_ignores_a_negative_index():
    view = _tmview(isvisible=True)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])

    view.select_match_index(-1)

    assert view.tmwindow.treeview.selected == []


def test_select_match_index_selects_and_activates_the_given_row():
    view = _tmview(isvisible=True)
    for source in ('first', 'second', 'third'):
        view.tmwindow.liststore.append([{'source': source}, ''])

    view.select_match_index(2)

    assert len(view.tmwindow.treeview.selected) == 1
    assert len(view.tmwindow.treeview.activated) == 1
    path, column = view.tmwindow.treeview.activated[0]
    assert column == 'tvc_match'
    itr = view.tmwindow.liststore.get_iter(path)
    assert view.tmwindow.liststore.get_value(itr, 0) == {'source': 'second'}


def test_select_match_index_does_nothing_past_the_end_of_the_list():
    view = _tmview(isvisible=True)
    view.tmwindow.liststore.append([{'source': 'only'}, ''])

    view.select_match_index(5)

    assert view.tmwindow.treeview.selected == []
    assert view.tmwindow.treeview.activated == []


# display_matches(): tooltip only names the first nine (Ctrl+1..Ctrl+9)


def test_display_matches_adds_a_shortcut_tooltip_for_the_first_nine_only():
    view = _tmview()
    shown = []
    view.show = lambda force=False: shown.append('show')
    view.update_geometry = lambda: shown.append('geometry')
    matches = [{'source': str(i)} for i in range(11)]

    view.display_matches(matches)

    tooltips = [row[1] for row in view.tmwindow.liststore]
    assert tooltips[:9] == ['Ctrl+%d' % n for n in range(1, 10)]
    assert tooltips[9:] == ['', '']
    assert shown == ['show', 'geometry']


def test_display_matches_shows_the_tm_target_of_an_adapted_match():
    view = _tmview()
    view.show = lambda force=False: None
    view.update_geometry = lambda: None
    adapted = {'target': 'Klik <b>hier</b>', 'tm_target': 'Klik <strong>hier</strong>'}

    view.display_matches([{'target': 'Klik hier'}, adapted])

    tooltips = [row[1] for row in view.tmwindow.liststore]
    assert tooltips == [
        'Ctrl+1',
        'Ctrl+2\nAdapted to this unit from: Klik <strong>hier</strong>',
    ]


def test_display_matches_clears_previous_matches_first():
    view = _tmview()
    view.tmwindow.liststore.append([{'source': 'stale'}, ''])
    view.show = lambda force=False: None
    view.update_geometry = lambda: None

    view.display_matches([])

    assert len(view.tmwindow.liststore) == 0


def test_display_matches_does_not_show_the_window_when_there_are_no_matches():
    view = _tmview()
    calls = []
    view.show = lambda force=False: calls.append('show')
    view.update_geometry = lambda: calls.append('geometry')

    view.display_matches([])

    assert calls == []


# show()/hide()/clear(): visibility guards


def test_show_shows_summoned_suggestions_even_when_they_are_off():
    store = Gtk.ListStore(GObject.TYPE_PYOBJECT, GObject.TYPE_STRING)
    store.append([object(), ''])
    view = _tmview(liststore=store, active=False)
    view.summoned = True

    view.show()

    assert view.isvisible is True


def test_show_does_nothing_when_the_suggestions_menu_item_is_inactive():
    view = _tmview(active=False)
    calls = []
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show()

    assert calls == []
    assert view.isvisible is False


def test_show_does_nothing_when_already_visible_and_not_forced():
    view = _tmview(isvisible=True)
    calls = []
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show()

    assert calls == []


def test_show_redisplays_an_already_visible_window_when_forced():
    view = _tmview(isvisible=True)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])
    calls = []
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show(force=True)

    assert calls == ['shown']


def test_show_does_nothing_while_shadowed_by_another_grab():
    view = _tmview(may_show=False)
    calls = []
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show()

    assert calls == []


def test_show_marks_a_blocked_match_as_pending_instead_of_dropping_it():
    view = _tmview(may_show=False)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])

    view.show()

    assert view._should_show_tmwindow is True


def test_show_displays_the_window_and_updates_state():
    view = _tmview()
    view.tmwindow.liststore.append([{'source': 'a'}, ''])
    view._should_show_tmwindow = True
    calls = []
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show()

    assert calls == ['shown']
    assert view.isvisible is True
    assert view._should_show_tmwindow is False


def test_show_places_the_window_before_showing_it():
    # Shown first, it would appear where it last was and then jump.
    target = object()
    view = _tmview(target=target)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])
    calls = []
    view.tmwindow.update_geometry = lambda widget: calls.append(('placed', widget))
    view.tmwindow.show_all = lambda: calls.append('shown')

    view.show()

    assert calls == [('placed', target), 'shown']


def test_hide_marks_the_window_as_not_visible():
    view = _tmview(isvisible=True)
    calls = []
    view.tmwindow.hide = lambda: calls.append('hidden')

    view.hide()

    assert calls == ['hidden']
    assert view.isvisible is False


def test_clear_empties_the_matches_and_hides_the_window():
    view = _tmview(isvisible=True)
    view.tmwindow.liststore.append([{'source': 'stale'}, ''])
    hidden = []
    view.tmwindow.hide = lambda: hidden.append(1)

    view.clear()

    assert len(view.tmwindow.liststore) == 0
    assert hidden == [1]


# _on_grab_notify_mainwindow(): a same-app modal dialog (Preferences)
# shadows the main window without a focus-out event, so grab-notify is
# what actually hides/re-shows the popup around it.


_STORECURSOR = object()
_ACTIVE = SimpleNamespace(props=SimpleNamespace(is_active=True))
_INACTIVE = SimpleNamespace(props=SimpleNamespace(is_active=False))


def _view_for_grab_notify(should_show=False, isvisible=False, storecursor=_STORECURSOR):
    view = _tmview(isvisible=isvisible)
    view._should_show_tmwindow = should_show
    view.controller = SimpleNamespace(storecursor=storecursor)
    view._get_selected_unit_view = lambda: 'the-selected-view'
    return view


def test_grab_notify_regained_focus_reshows_a_pending_window():
    view = _view_for_grab_notify(should_show=True, isvisible=False)
    shown = []
    view.show = lambda: shown.append('shown')
    geometry_calls = []
    view.tmwindow.update_geometry = lambda widget: geometry_calls.append(widget)

    view._on_grab_notify_mainwindow(_ACTIVE, True)

    assert view._may_show_tmwindow is True
    assert shown == ['shown']
    assert geometry_calls == ['the-selected-view']


def test_grab_notify_regained_focus_skips_show_when_nothing_was_pending():
    view = _view_for_grab_notify(should_show=False, isvisible=False)
    shown = []
    view.show = lambda: shown.append('shown')

    view._on_grab_notify_mainwindow(_ACTIVE, True)

    assert shown == []


def test_grab_notify_regained_focus_skips_show_when_already_visible():
    view = _view_for_grab_notify(should_show=True, isvisible=True)
    shown = []
    view.show = lambda: shown.append('shown')

    view._on_grab_notify_mainwindow(_ACTIVE, True)

    assert shown == []


def test_grab_notify_regained_focus_skips_show_without_a_loaded_store():
    view = _view_for_grab_notify(should_show=True, isvisible=False, storecursor=None)
    shown = []
    view.show = lambda: shown.append('shown')

    view._on_grab_notify_mainwindow(_ACTIVE, True)

    assert shown == []


def test_grab_notify_ending_in_another_window_shows_nothing_over_it():
    # #4797: a menu or dialog closing in another Virtaal window (same
    # window group) ends a grab while the main window stays inactive.
    view = _view_for_grab_notify(should_show=True, isvisible=False)
    view._may_show_tmwindow = False
    shown = []
    view.show = lambda: shown.append('shown')

    view._on_grab_notify_mainwindow(_INACTIVE, True)

    assert shown == []
    assert view._may_show_tmwindow is False


def test_grab_notify_shadowed_hides_a_visible_window_and_marks_it_pending():
    view = _view_for_grab_notify(isvisible=True)
    hidden = []
    view.hide = lambda: hidden.append('hidden')

    view._on_grab_notify_mainwindow(_ACTIVE, False)

    assert view._may_show_tmwindow is False
    assert hidden == ['hidden']
    assert view._should_show_tmwindow is True


def test_grab_notify_shadowed_does_nothing_when_already_hidden():
    view = _view_for_grab_notify(isvisible=False)
    hidden = []
    view.hide = lambda: hidden.append('hidden')

    view._on_grab_notify_mainwindow(_ACTIVE, False)

    assert hidden == []
    assert view._may_show_tmwindow is False


# _on_active_notify_mainwindow(): real WM-level focus changes (Alt+Tab
# to another app), which grab-notify never sees.


def test_active_notify_mainwindow_hides_a_visible_window_when_deactivated():
    view = _view_for_grab_notify(isvisible=True)
    hidden = []
    view.hide = lambda: hidden.append('hidden')

    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=False)), None)

    assert view._may_show_tmwindow is False
    assert hidden == ['hidden']
    assert view._should_show_tmwindow is True


def test_active_notify_mainwindow_keeps_the_window_under_a_matchs_menu():
    # #2014: the menu's grab deactivates the main window.
    view = _view_for_grab_notify(isvisible=True)
    hidden = []
    view.hide = lambda: hidden.append('hidden')
    view._match_menu = SimpleNamespace(get_visible=lambda: True)

    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=False)), None)

    assert hidden == []
    assert view._may_show_tmwindow is True


def test_active_notify_mainwindow_reshows_a_pending_window_when_activated():
    view = _view_for_grab_notify(should_show=True, isvisible=False)
    shown = []
    view.show = lambda: shown.append('shown')
    geometry_calls = []
    view.tmwindow.update_geometry = lambda widget: geometry_calls.append(widget)

    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=True)), None)

    assert view._may_show_tmwindow is True
    assert shown == ['shown']
    assert geometry_calls == ['the-selected-view']


def _view_behind_a_dialog(monkeypatch, modal=True):
    view = _tmview(may_show=False)
    view.controller.storecursor = _STORECURSOR
    view._get_selected_unit_view = lambda: None
    view.tmwindow.liststore.append([{'source': 'a'}, ''])
    view._should_show_tmwindow = True
    shown = []
    view.tmwindow.show_all = lambda: shown.append('shown')
    dialog = Gtk.Window()
    dialog.set_modal(modal)
    monkeypatch.setattr(Gtk, 'grab_get_current', lambda: dialog)
    return view, shown


def test_suggestions_stay_hidden_when_the_main_window_is_activated_behind_a_dialog(monkeypatch):
    # macOS makes the main window active when one of several stacked
    # dialogs closes (a source's Configure… over Settings).
    view, shown = _view_behind_a_dialog(monkeypatch)

    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=True)), None)
    view.show()

    assert shown == []
    assert view._should_show_tmwindow is True


def test_suggestions_show_when_the_last_dialog_closes(monkeypatch):
    view, shown = _view_behind_a_dialog(monkeypatch)
    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=True)), None)
    monkeypatch.setattr(Gtk, 'grab_get_current', lambda: None)

    view._on_grab_notify_mainwindow(_ACTIVE, True)

    assert shown == ['shown']


def test_a_window_without_modality_does_not_keep_suggestions_hidden(monkeypatch):
    view, shown = _view_behind_a_dialog(monkeypatch, modal=False)

    view._on_active_notify_mainwindow(SimpleNamespace(props=SimpleNamespace(is_active=True)), None)

    assert shown == ['shown']


# #4797: a unit change while the main window is inactive must not leave
# the previous unit's matches to show when it is active again.


def _view_hidden_by_another_window():
    view = _view_for_grab_notify(isvisible=True)
    view.tmwindow.liststore.append([{'target': 'Maak oop'}, ''])
    view._on_active_notify_mainwindow(_INACTIVE, None)
    assert view._should_show_tmwindow is True
    return view


def _controller_for(view, unit, monkeypatch):
    monkeypatch.setattr(
        'virtaal.plugins.tm.tmcontroller.GLib.timeout_add', lambda delay, cb: 'timeout-id'
    )
    controller = TMController.__new__(TMController)
    controller.view = view
    controller.storecursor = object()
    controller.unit = unit
    controller._delay_id = None
    controller.main_controller = SimpleNamespace(
        unit_controller=SimpleNamespace(view=SimpleNamespace(connect=lambda *a: 'sig'))
    )
    return controller


@pytest.mark.parametrize('translated', [True, False])
def test_refocus_after_a_unit_change_shows_no_earlier_matches(translated, monkeypatch):
    # Translated: no query at all. Untranslated: refocused before the
    # new query is sent.
    view = _view_hidden_by_another_window()
    view.mnu_suggestions = SimpleNamespace(get_active=lambda: True)
    unit = SimpleNamespace(istranslated=lambda: translated, hasplural=lambda: False)
    controller = _controller_for(view, unit, monkeypatch)
    shown = []
    view.show = lambda: shown.append('shown')

    controller.update_suggestions()
    view._on_active_notify_mainwindow(_ACTIVE, None)

    assert shown == []
    assert len(view.tmwindow.liststore) == 0


# _on_configure_mainwindow(): recompute geometry only for a pending
# (shadowed-but-should-show) window, not on every window move/resize.


def _configure_event(x=10, y=20, width=800, height=600):
    return SimpleNamespace(x=x, y=y, width=width, height=height)


def test_configure_mainwindow_recalculates_when_a_show_is_pending():
    # bug 1809: tvc_tm_source needs an explicit queue_resize() here or
    # its width calculation goes unbounded on the next real layout.
    view = _tmview()
    view._should_show_tmwindow = True
    view.tmwindow.tvc_tm_source = SimpleNamespace(queue_resize=lambda: calls.append('resize'))
    calls = []
    view.update_geometry = lambda: calls.append('geometry')

    view._on_configure_mainwindow(None, _configure_event())

    assert calls == ['resize', 'geometry']


def test_configure_mainwindow_does_nothing_without_a_pending_show():
    view = _tmview()
    view._should_show_tmwindow = False
    calls = []
    view.update_geometry = lambda: calls.append('geometry')

    view._on_configure_mainwindow(None, _configure_event())  # must not raise

    assert calls == []


# Moving or resizing the main window (#3924) #


def _moving_view(monkeypatch, isvisible=True, is_active=True):
    view = _view_for_grab_notify(isvisible=isvisible)
    events = []
    view.hide = lambda: (events.append('hide'), setattr(view, 'isvisible', False))
    view.show = lambda: (events.append('show'), setattr(view, 'isvisible', True))
    view.tmwindow.update_geometry = lambda widget: events.append('geometry')
    view.controller.main_controller = SimpleNamespace(
        view=SimpleNamespace(
            main_window=SimpleNamespace(props=SimpleNamespace(is_active=is_active))
        )
    )
    timers = []
    monkeypatch.setattr(
        'virtaal.plugins.tm.tmview.GLib.timeout_add', lambda ms, f: timers.append(f) or len(timers)
    )
    monkeypatch.setattr('virtaal.plugins.tm.tmview.GLib.source_remove', lambda timer_id: None)
    view._on_configure_mainwindow(None, _configure_event())  # where the window starts
    return view, events, timers


def test_moving_the_main_window_hides_suggestions_until_it_settles(monkeypatch):
    view, events, timers = _moving_view(monkeypatch)

    view._on_configure_mainwindow(None, _configure_event(x=50))
    view._on_configure_mainwindow(None, _configure_event(x=90))

    assert events == ['hide']
    timers[-1]()
    assert events == ['hide', 'show', 'geometry']


def test_suggestions_stay_hidden_while_the_main_window_moves(monkeypatch):
    # E.g. a query finishing, or focus changing, mid-drag.
    view, events, _timers = _moving_view(monkeypatch)
    view._on_configure_mainwindow(None, _configure_event(x=50))

    view._on_mainwindow_focus_gained()

    assert events == ['hide']


def test_a_configure_without_a_move_leaves_suggestions_alone(monkeypatch):
    view, events, timers = _moving_view(monkeypatch)

    view._on_configure_mainwindow(None, _configure_event())

    assert events == []
    assert timers == []


def test_suggestions_hidden_before_the_move_stay_hidden(monkeypatch):
    view, events, timers = _moving_view(monkeypatch, isvisible=False)

    view._on_configure_mainwindow(None, _configure_event(x=50))
    timers[-1]()

    assert events == []


def test_suggestions_wait_for_focus_if_the_window_isnt_active_when_it_settles(monkeypatch):
    view, events, timers = _moving_view(monkeypatch, is_active=False)

    view._on_configure_mainwindow(None, _configure_event(x=50))
    timers[-1]()
    assert events == ['hide']

    view._on_mainwindow_focus_gained()
    assert events == ['hide', 'show', 'geometry']


# _on_store_view_scroll() / _on_toggle_show_tm()


def test_store_view_scroll_hides_a_visible_window_once_the_target_is_out_of_view():
    view = _tmview(isvisible=True)
    hidden = []
    view.hide = lambda: hidden.append(1)
    view._selected_target_in_view = lambda: False

    view._on_store_view_scroll()

    assert hidden == [1]


def test_store_view_scroll_moves_the_window_while_the_target_is_in_view():
    # The list scrolls to keep a target that grows while typing in view.
    view = _tmview(isvisible=True)
    calls = []
    view.hide = lambda: calls.append('hide')
    view.update_geometry = lambda: calls.append('geometry')
    view._selected_target_in_view = lambda: True

    view._on_store_view_scroll()

    assert calls == ['geometry']


def test_selected_target_in_view_follows_the_list_scroll_position():
    target = Gtk.TextView()
    target.set_size_request(200, 30)
    content = Gtk.VBox()
    content.pack_start(target, False, False, 0)
    filler = Gtk.Label()
    filler.set_size_request(-1, 1000)
    content.pack_start(filler, False, False, 0)
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_size_request(200, 100)
    scrolled.add(content)
    window = Gtk.OffscreenWindow()
    window.add(scrolled)
    window.show_all()
    _process_events()
    view = _tmview(isvisible=True, target=target)
    view.controller.main_controller.store_controller = SimpleNamespace(
        view=SimpleNamespace(parent_widget=scrolled)
    )

    assert view._selected_target_in_view()

    scrolled.get_vadjustment().set_value(500)
    _process_events()

    assert not view._selected_target_in_view()

    window.destroy()


def test_store_view_scroll_does_nothing_when_already_hidden():
    view = _tmview(isvisible=False)
    hidden = []
    view.hide = lambda: hidden.append(1)

    view._on_store_view_scroll()

    assert hidden == []


def test_toggle_show_tm_hides_when_deactivated_while_visible():
    view = _tmview(isvisible=True, active=False)
    hidden = []
    view.hide = lambda: hidden.append(1)

    view._on_toggle_show_tm()

    assert hidden == [1]


def test_toggle_show_tm_keeps_summoned_suggestions_when_turned_off():
    view = _tmview(isvisible=True, active=False)
    view.summoned = True
    hidden = []
    view.hide = lambda: hidden.append(True)

    view._on_toggle_show_tm()

    assert hidden == []


def test_toggle_show_tm_updates_suggestions_when_activated_while_hidden():
    view = _tmview(isvisible=False, active=True)
    view.controller = SimpleNamespace(update_suggestions=lambda: queries.append(1))
    queries = []

    view._on_toggle_show_tm()

    assert queries == [1]


def test_toggle_show_tm_does_nothing_when_state_already_matches():
    view = _tmview(isvisible=True, active=True)
    hidden = []
    view.hide = lambda: hidden.append(1)

    view._on_toggle_show_tm()  # must not raise

    assert hidden == []


# get_target_width() / _get_selected_unit_view()


def test_get_target_width_returns_minus_one_without_a_unit_view():
    view = TMView.__new__(TMView)
    view.controller = SimpleNamespace()

    assert view.get_target_width() == -1


def test_get_target_width_reads_the_focused_targets_allocation():
    view = TMView.__new__(TMView)
    textview = SimpleNamespace(get_allocation=lambda: SimpleNamespace(width=321))
    view.controller = SimpleNamespace(
        unit_view=SimpleNamespace(focused_target_n=0, targets=[textview])
    )

    assert view.get_target_width() == 321


def test_get_selected_unit_view_returns_none_without_a_focused_unit():
    view = TMView.__new__(TMView)
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=SimpleNamespace(view=SimpleNamespace(focused_target_n=None, targets=[]))
        )
    )

    assert view._get_selected_unit_view() is None


def test_get_selected_unit_view_returns_the_focused_target():
    view = TMView.__new__(TMView)
    target = object()
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=SimpleNamespace(
                view=SimpleNamespace(focused_target_n=1, targets=['first', target])
            )
        )
    )

    assert view._get_selected_unit_view() is target


# destroy() / select_backends() / select_match() / update_geometry() #


def test_destroy_disconnects_signals_and_removes_the_suggestions_menu_item():
    view = TMView.__new__(TMView)
    view._move_settle_id = None
    disconnected = []
    view._signal_tracker = SimpleNamespace(disconnect_all=lambda: disconnected.append(True))
    removed = []
    view.accel_group = Gtk.AccelGroup()
    view.menu = SimpleNamespace(remove=removed.append, get_accel_group=lambda: None)
    view.mnu_suggestions = object()
    view.mnu_summon = object()
    gesture = Gtk.GestureMultiPress.new(Gtk.Window())
    gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    view._mainwindow_press = gesture
    destroyed = []
    view._match_menu = SimpleNamespace(destroy=lambda: destroyed.append('menu'))
    view.tmwindow = SimpleNamespace(destroy=lambda: destroyed.append('window'))
    removed_groups = []
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(remove_accel_group=removed_groups.append)
        )
    )

    view.destroy()

    assert disconnected == [True]
    assert removed == [view.mnu_suggestions, view.mnu_summon]
    assert destroyed == ['menu', 'window']
    assert removed_groups == [view.accel_group]
    assert gesture.get_propagation_phase() == Gtk.PropagationPhase.NONE
    assert view._mainwindow_press is None


def test_destroy_takes_its_shortcuts_and_window_away(real_tmview):
    # #4898: after turning the plug-in off, Ctrl+1 still acted on the
    # destroyed view, and its suggestions window stayed.
    view, main_window, _added = real_tmview()
    main_window.add_accel_group(view.accel_group)
    view.controller.main_controller.view.remove_accel_group = main_window.remove_accel_group
    destroyed = []
    view.tmwindow.connect('destroy', lambda *_args: destroyed.append(True))

    view.destroy()

    assert view.accel_group not in Gtk.accel_groups_from_object(main_window)
    assert view.menu.get_accel_group() is not view.accel_group
    assert destroyed == [True]


def test_select_backends_delegates_to_the_backend_selector(monkeypatch):
    view = TMView.__new__(TMView)
    view.controller = SimpleNamespace(
        main_controller='main-controller', plugin_controller='plugin-controller', config='config'
    )
    calls = []
    monkeypatch.setattr(
        'virtaal.views.backendselect.select_backends', lambda *a, **k: calls.append((a, k))
    )
    parent = object()

    view.select_backends(parent)

    args, kwargs = calls[0]
    assert args == ('main-controller', 'plugin-controller', 'config', 'basetmmodel')
    assert kwargs['parent'] is parent


def test_select_match_delegates_to_the_controller():
    view = TMView.__new__(TMView)
    calls = []
    view.controller = SimpleNamespace(select_match=calls.append)

    view.select_match({'source': 'x'})

    assert calls == [{'source': 'x'}]


def test_update_geometry_updates_the_tmwindow_when_a_target_is_focused(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.plugins.tm.tmview.GLib.idle_add', idle_calls.append)
    view = TMView.__new__(TMView)
    view._get_selected_unit_view = lambda: 'the-target'
    updated = []
    view.tmwindow = SimpleNamespace(update_geometry=updated.append)

    view.update_geometry()

    assert len(idle_calls) == 1
    idle_calls[0]()  # run the deferred update for real

    assert updated == ['the-target']


def test_update_geometry_does_nothing_without_a_focused_target(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.plugins.tm.tmview.GLib.idle_add', idle_calls.append)
    view = TMView.__new__(TMView)
    view._get_selected_unit_view = lambda: None
    updated = []
    view.tmwindow = SimpleNamespace(update_geometry=updated.append)

    view.update_geometry()
    idle_calls[0]()

    assert updated == []


# _on_grab_notify_mainwindow()'s popup-menu guard (#3689) #


def test_grab_notify_shadowed_by_a_popup_menu_does_not_hide(monkeypatch):
    view = _view_for_grab_notify(isvisible=True)
    hidden = []
    view.hide = lambda: hidden.append('hidden')
    monkeypatch.setattr(Gtk, 'grab_get_current', lambda: Gtk.Menu())

    view._on_grab_notify_mainwindow(_ACTIVE, False)

    assert hidden == []


# remaining trivial event handlers #


def test_on_hide_tm_hides_the_window_and_takes_the_key():
    view = TMView.__new__(TMView)
    view.isvisible = True
    hidden = []
    view.hide = lambda: hidden.append(1)

    assert view._on_hide_tm(None, None, None, None) is True
    assert hidden == [1]


def test_on_hide_tm_leaves_escape_alone_when_nothing_is_shown():
    view = TMView.__new__(TMView)
    view.isvisible = False
    view.hide = lambda: pytest.fail('nothing to hide')

    assert view._on_hide_tm(None, None, None, None) is False


def test_on_hide_tm_closes_a_popup_over_the_suggestions_first(monkeypatch):
    from virtaal.views.widgets.popupwidgetbutton import PopupWidgetButton

    monkeypatch.setattr(PopupWidgetButton, 'hide_open_popup', classmethod(lambda cls: True))
    view = TMView.__new__(TMView)
    view.isvisible = True
    view.hide = lambda: pytest.fail('the suggestions stay until the next Escape')

    assert view._on_hide_tm(None, None, None, None) is True


def test_on_row_activated_selects_the_matched_row():
    view = _tmview()
    view.tmwindow.liststore.append([{'source': 'picked'}, ''])
    itr = view.tmwindow.liststore.get_iter_first()
    path = view.tmwindow.liststore.get_path(itr)
    selected = []
    view.select_match = selected.append
    treeview = SimpleNamespace(get_model=lambda: view.tmwindow.liststore)

    view._on_row_activated(treeview, path, 'column')

    assert selected == [{'source': 'picked'}]


def test_on_select_match_selects_the_index_from_the_accelerator_keyval():
    view = TMView.__new__(TMView)
    calls = []
    view.select_match_index = calls.append

    view._on_select_match(None, None, Gdk.KEY_0 + 3, None)

    assert calls == [3]


# Ctrl+Shift+N: insert match N at the cursor (Q15)

CTRL_SHIFT = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK


def _key_event(keyval, state, keycode=None):
    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.key.keyval = keyval
    event.key.state = state
    event.key.hardware_keycode = _keycode_of(keyval) if keycode is None else keycode
    return event


def _keycode_of(keyval):
    keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
    return keymap.get_entries_for_keyval(keyval)[1][0].keycode


@pytest.mark.parametrize('n', [1, 5, 9])
def test_ctrl_shift_digit_gives_the_digit(n):
    assert insert_shortcut_digit(_key_event(Gdk.KEY_0 + n, CTRL_SHIFT)) == n


def test_ctrl_shift_digit_matches_the_key_when_shift_gives_a_symbol():
    # US: Shift+1 is "!"; the digit is the pressed key's own.
    event = _key_event(Gdk.KEY_exclam, CTRL_SHIFT, keycode=_keycode_of(Gdk.KEY_1))

    assert insert_shortcut_digit(event) == 1


def test_ctrl_shift_digit_takes_the_keypad_digits():
    assert insert_shortcut_digit(_key_event(Gdk.KEY_KP_3, CTRL_SHIFT)) == 3


@pytest.mark.parametrize(
    'keyval, state',
    [
        (Gdk.KEY_1, Gdk.ModifierType.CONTROL_MASK),  # Ctrl+1 selects instead
        (Gdk.KEY_exclam, Gdk.ModifierType.SHIFT_MASK),  # typing "!"
        (Gdk.KEY_1, CTRL_SHIFT | Gdk.ModifierType.MOD1_MASK),
        (Gdk.KEY_0, CTRL_SHIFT),
        (Gdk.KEY_a, CTRL_SHIFT),
    ],
)
def test_other_keys_are_not_the_insert_shortcut(keyval, state):
    assert insert_shortcut_digit(_key_event(keyval, state)) is None


def test_insert_match_index_inserts_the_nth_shown_match():
    view = _tmview(isvisible=True)
    inserted = []
    view.controller.insert_match = inserted.append
    for source in ('first', 'second', 'third'):
        view.tmwindow.liststore.append([{'source': source}, ''])

    assert view.insert_match_index(2) is True

    assert inserted == [{'source': 'second'}]
    # Inserting doesn't pick the row as Ctrl+N does.
    assert view.tmwindow.treeview.activated == []


@pytest.mark.parametrize('isvisible, index', [(False, 1), (True, 0), (True, 4)])
def test_insert_match_index_needs_a_shown_match(isvisible, index):
    view = _tmview(isvisible=isvisible)
    view.controller.insert_match = lambda match: pytest.fail('nothing to insert')
    for source in ('first', 'second', 'third'):
        view.tmwindow.liststore.append([{'source': source}, ''])

    assert view.insert_match_index(index) is False


def test_ctrl_shift_digit_in_the_main_window_inserts_that_match():
    inserted = []
    view, main_window, _groups = _real_tmview(insert_match=inserted.append)
    view.isvisible = True
    for target in ('first', 'second'):
        view.tmwindow.liststore.append([{'source': 's', 'target': target}, ''])
    event = _key_event(Gdk.KEY_at, CTRL_SHIFT, keycode=_keycode_of(Gdk.KEY_2))

    handled = main_window.emit('key-press-event', event)

    assert handled is True
    assert [match['target'] for match in inserted] == ['second']


def test_ctrl_digit_in_the_main_window_is_left_to_the_accelerator():
    view, main_window, _groups = _real_tmview(insert_match=lambda m: pytest.fail('inserted'))
    view.isvisible = True
    view.tmwindow.liststore.append([{'source': 's', 'target': 't'}, ''])

    event = _key_event(Gdk.KEY_1, Gdk.ModifierType.CONTROL_MASK)

    assert view._on_mainwindow_key_press(main_window, event) is False


def test_on_store_closed_hides_and_disables_the_suggestions_toggle():
    view = TMView.__new__(TMView)
    calls = []
    view.hide = lambda: calls.append('hide')
    view.mnu_suggestions = SimpleNamespace(set_sensitive=lambda v: calls.append(('sensitive', v)))
    view.mnu_summon = SimpleNamespace(set_sensitive=lambda v: calls.append(('summon sensitive', v)))

    view._on_store_closed(None)

    assert calls == ['hide', ('sensitive', False), ('summon sensitive', False)]


def test_on_store_loaded_enables_the_suggestions_toggle():
    view = TMView.__new__(TMView)
    calls = []
    view.mnu_suggestions = SimpleNamespace(set_sensitive=calls.append)
    view.mnu_summon = SimpleNamespace(set_sensitive=calls.append)

    view._on_store_loaded(None)

    assert calls == [True, True]


# __init__() / _setup_key_bindings() / _setup_menu_items() #


def test_setup_key_bindings_registers_hide_and_select_match_accelerators(monkeypatch):
    view = TMView.__new__(TMView)
    added = []
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(view=SimpleNamespace(add_accel_group=added.append))
    )
    registered = []
    monkeypatch.setattr(Gtk.AccelMap, 'add_entry', lambda path, key, mods: registered.append(path))

    view._setup_key_bindings()

    assert registered[0] == "<Virtaal>/TM/Hide TM"
    assert registered[1:] == ["<Virtaal>/TM/Select match %d" % i for i in range(1, 10)]
    assert added == [view.accel_group]


def _real_builder():
    builder = Gtk.Builder()
    builder.add_from_file('share/virtaal/virtaal.ui')
    return builder


def _view_for_menu_items(started, store=None):
    view = TMView.__new__(TMView)
    view.accel_group = Gtk.AccelGroup()
    view.isvisible = False
    view.summoned = False
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(menubar=None, gui=_real_builder()),
            store_controller=SimpleNamespace(get_store=lambda: store),
        ),
        update_suggestions=lambda: started.append('update'),
        summon=lambda: started.append('summon'),
    )
    return view


def test_setup_menu_items_adds_a_translation_suggestions_toggle():
    started = []
    view = _view_for_menu_items(started, store=object())

    view._setup_menu_items()

    assert view.mnu_suggestions in view.menu.get_children()
    assert view.mnu_suggestions.get_active() is True
    # set_active(True) fires 'toggled' for real - nothing was visible yet
    assert started == ['update']

    def shortcut(item):
        _found, key = Gtk.AccelMap.lookup_entry(item.get_accel_path())
        return key.accel_key, key.accel_mods

    # Cmd+F9 on macOS, via virtaal.accel
    assert shortcut(view.mnu_suggestions) == (Gdk.KEY_F9, Gdk.ModifierType.CONTROL_MASK)
    assert shortcut(view.mnu_summon) == (Gdk.KEY_F9, 0)
    view.mnu_summon.activate()
    assert started == ['update', 'summon']


def test_setup_menu_items_disables_both_items_with_no_file_open():
    view = _view_for_menu_items([])

    view._setup_menu_items()

    assert view.mnu_suggestions.get_sensitive() is False
    assert view.mnu_summon.get_sensitive() is False


def test_setup_menu_items_enables_both_items_with_a_file_already_open():
    # The plugin can be enabled in Preferences while a file is open.
    view = _view_for_menu_items([], store=object())

    view._setup_menu_items()

    assert view.mnu_suggestions.get_sensitive() is True
    assert view.mnu_summon.get_sensitive() is True


class _FakeSignalSource(GObjectWrapper):
    __gtype_name__ = 'TMViewTestStoreController'
    __gsignals__ = {
        'store-closed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'store-loaded': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'store-saved': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }


def _real_tmview(**controller_attrs):
    controller_attrs.setdefault('update_suggestions', lambda: None)
    main_window = Gtk.Window()
    store_controller = _FakeSignalSource()
    store_controller.view = SimpleNamespace(parent_widget=Gtk.ScrolledWindow())
    store_controller.get_store = lambda: None
    added_accel_groups = []
    controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(
                menubar=None,
                gui=_real_builder(),
                main_window=main_window,
                add_accel_group=added_accel_groups.append,
                remove_accel_group=added_accel_groups.remove,
            ),
            store_controller=store_controller,
        ),
        **controller_attrs,
    )
    return TMView(controller, max_matches=5), main_window, added_accel_groups


@pytest.fixture
def real_tmview():
    """_real_tmview(), with each view and its windows destroyed after the test."""
    made = []

    def make(**controller_attrs):
        made.append(_real_tmview(**controller_attrs))
        return made[-1]

    yield make
    for view, main_window, _added in made:
        if view._mainwindow_press is not None:  # not already destroyed by the test
            view.destroy()
        main_window.destroy()


def test_init_wires_key_bindings_menu_and_store_signals(real_tmview):
    view, main_window, added_accel_groups = real_tmview()

    assert view.max_matches == 5
    assert view.isvisible is False
    assert view._may_show_tmwindow == main_window.props.is_active
    assert added_accel_groups == [view.accel_group]
    assert view.mnu_suggestions.get_active() is True
    assert len(view._signal_tracker._ids) == 12


# suspend() / resume(): kept hidden while the target's completion list is open


def test_suspend_hides_a_visible_window_until_resume():
    view = _view_for_grab_notify(isvisible=True)
    shown = []
    view.show = lambda: shown.append('shown')

    view.suspend()

    assert view.isvisible is False
    assert view._may_show_tmwindow is False

    view.resume()

    assert shown == ['shown']


def test_matches_arriving_while_suspended_wait_for_resume():
    view = _view_for_grab_notify(isvisible=False)
    view.tmwindow.liststore.append([{'source': 'a'}, ''])

    view.suspend()
    view.show()

    assert view.isvisible is False
    assert view._should_show_tmwindow is True


# #3972: never show an empty TM window


def test_show_does_nothing_without_matches():
    view = _tmview(isvisible=False)
    shown = []
    view.tmwindow.show_all = lambda: shown.append(True)

    view.show()

    assert shown == []
    assert view.isvisible is False


def test_clear_drops_a_pending_show():
    view = _view_for_grab_notify(should_show=True, isvisible=False)
    shown = []
    view.show = lambda: shown.append('shown')

    view.clear()
    view._on_mainwindow_focus_gained()

    assert shown == []


# _on_editor_size_allocate(): the target grows and shrinks while typing


def test_editor_size_change_moves_the_visible_window():
    view = _tmview(isvisible=True)
    calls = []
    view.update_geometry = lambda: calls.append('geometry')

    view._on_editor_size_allocate(None, SimpleNamespace(y=10, height=40))
    view._on_editor_size_allocate(None, SimpleNamespace(y=10, height=40))
    view._on_editor_size_allocate(None, SimpleNamespace(y=10, height=30))

    assert calls == ['geometry', 'geometry']


def test_an_editor_moved_with_its_row_moves_the_visible_window():
    # Its allocation is the same in the next unit's row: only its window moves.
    view = _tmview(isvisible=True)
    calls = []
    view.update_geometry = lambda: calls.append('geometry')
    origin = SimpleNamespace(x=0, y=200)
    editor = SimpleNamespace(get_window=lambda: SimpleNamespace(get_origin=lambda: origin))

    view._on_editor_size_allocate(editor, SimpleNamespace(y=0, height=134))
    view._on_editor_size_allocate(editor, SimpleNamespace(y=0, height=134))
    origin = SimpleNamespace(x=0, y=230)
    view._on_editor_size_allocate(editor, SimpleNamespace(y=0, height=134))

    assert calls == ['geometry', 'geometry']


def test_editor_size_change_leaves_a_hidden_window_alone():
    view = _tmview(isvisible=False)
    calls = []
    view.update_geometry = lambda: calls.append('geometry')

    view._on_editor_size_allocate(None, SimpleNamespace(y=10, height=40))

    assert calls == []


def test_show_follows_the_unit_editor_once():
    view = _tmview()
    editor = Gtk.Box()
    view.controller.main_controller.unit_controller.view._widgets['vbox_editor'] = editor
    view._signal_tracker = SimpleNamespace(connected=[])
    view._signal_tracker.connect = lambda widget, signal, handler: (
        view._signal_tracker.connected.append((widget, signal))
    )

    view._follow_editor()
    view._follow_editor()

    assert view._signal_tracker.connected == [(editor, 'size-allocate')]


# #2014: a suggestion row's context menu - Copy, Insert at Cursor


def _button_press(button, x_root=110.0, y_root=210.0):
    window = Gtk.Window()
    window.realize()
    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    event.button.window = window.get_window()
    event.button.button = button
    event.button.x = event.button.y = 5.0
    event.button.x_root, event.button.y_root = x_root, y_root
    return event


def _screen_area(x, y, width, height):
    """A stand-in GdkWindow at (x, y) on the screen."""
    return SimpleNamespace(
        get_origin=lambda: (True, x, y), get_width=lambda: width, get_height=lambda: height
    )


def _menu_view(monkeypatch, real_tmview, inserted=None):
    view, _main_window, _groups = real_tmview(
        insert_match=(inserted if inserted is not None else []).append
    )
    for target in ('first', 'second'):
        view.tmwindow.liststore.append([{'source': 's', 'target': target}, ''])
    treeview = view.tmwindow.treeview
    # Rows have no area until the window is shown: hit the second one.
    second = Gtk.TreePath.new_from_indices([1])
    monkeypatch.setattr(treeview, 'get_path_at_pos', lambda x, y: (second, None, 0, 0))
    # The suggestions are on screen at (100, 200), 300x80.
    monkeypatch.setattr(view.tmwindow, 'get_mapped', lambda: True)
    monkeypatch.setattr(treeview, 'get_bin_window', lambda: _screen_area(100, 200, 300, 80))
    popups = []
    monkeypatch.setattr(view._match_menu, 'popup_at_pointer', popups.append)
    return view, popups


def _menu_items(view):
    return {item.get_label(): item for item in view._match_menu.get_children()}


def test_the_match_menu_has_copy_and_insert_with_mnemonics(real_tmview):
    view = real_tmview()[0]
    items = view._match_menu.get_children()

    assert [item.get_label() for item in items] == [
        GLib.dgettext('gtk30', '_Copy'),
        '_Insert at Cursor',
    ]
    assert all(item.get_use_underline() for item in items)


def test_right_clicking_a_row_opens_the_menu_for_that_match(monkeypatch, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)
    event = _button_press(3)

    handled = view.tmwindow.treeview.emit('button-press-event', event)

    assert handled is True
    assert len(popups) == 1
    assert view._menu_match['target'] == 'second'
    model, itr = view.tmwindow.treeview.get_selection().get_selected()
    assert model.get_value(itr, 0)['target'] == 'second'


def test_left_clicking_a_row_leaves_it_to_the_treeview(monkeypatch, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)

    view._on_treeview_button_press(view.tmwindow.treeview, _button_press(1))

    assert popups == []
    assert view._menu_match is None


def test_copy_puts_the_matchs_text_on_the_clipboard(monkeypatch, real_tmview):
    view, _popups = _menu_view(monkeypatch, real_tmview)
    copied = []
    clipboard = SimpleNamespace(set_text=lambda text, length: copied.append(text))
    monkeypatch.setattr(Gtk.Clipboard, 'get', lambda selection: clipboard)
    view._on_treeview_button_press(view.tmwindow.treeview, _button_press(3))

    _menu_items(view)[GLib.dgettext('gtk30', '_Copy')].activate()

    assert copied == ['second']


def test_insert_at_cursor_inserts_the_match(monkeypatch, real_tmview):
    inserted = []
    view, _popups = _menu_view(monkeypatch, real_tmview, inserted)
    view._on_treeview_button_press(view.tmwindow.treeview, _button_press(3))

    _menu_items(view)['_Insert at Cursor'].activate()

    assert [match['target'] for match in inserted] == ['second']


def test_a_right_click_on_the_rows_own_window_uses_its_position_there(monkeypatch, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)
    treeview = view.tmwindow.treeview
    treeview.realize()
    bin_window = Gtk.TreeView.get_bin_window(treeview)
    monkeypatch.setattr(treeview, 'get_bin_window', lambda: bin_window)
    looked_up = []
    second = Gtk.TreePath.new_from_indices([1])
    monkeypatch.setattr(
        treeview, 'get_path_at_pos', lambda x, y: looked_up.append((x, y)) or (second, None, 0, 0)
    )
    event = _button_press(3, x_root=900.0)
    event.button.window = bin_window
    event.button.x, event.button.y = 7.0, 9.0

    view._on_treeview_button_press(treeview, event)

    assert looked_up == [(7, 9)]
    assert len(popups) == 1


def _open_menu_on_first_row(view):
    view._menu_match = view.tmwindow.liststore[0][0]
    view.tmwindow.treeview.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))


# Q15: the target's context menu, Insert Suggestion


def _target_menu_view(real_tmview, qualities=(85, None), inserted=None):
    view, _main_window, _groups = real_tmview(
        insert_match=lambda match, textbox: (inserted if inserted is not None else []).append(
            (match['target'], textbox)
        ),
        match_text=lambda match: 'text of\n%s' % match['target'],
    )
    for n, quality in enumerate(qualities):
        view.tmwindow.liststore.append([{'target': 'm%d' % n, 'quality': quality}, ''])
    textbox = Gtk.TextView()
    textbox.get_buffer().set_text('Maak die lêer oop')
    view._connect_targets(None, [textbox])
    return view, textbox


_menus = []


def _popup(textbox):
    menu = Gtk.Menu()
    _menus[:] = [menu]  # Its items go with it.
    textbox.emit('populate-popup', menu)
    return [item for item in menu.get_children() if not isinstance(item, Gtk.SeparatorMenuItem)]


def test_the_target_menu_lists_the_suggestions_with_their_percentage(monkeypatch, real_tmview):
    # Numbers as English writes them, whatever language another test left.
    monkeypatch.setattr(pan_app, 'ui_language', 'en')
    _view, textbox = _target_menu_view(real_tmview)

    (item,) = _popup(textbox)

    assert item.get_label() == 'Insert _Suggestion'
    assert item.get_use_underline()
    labels = [entry.get_label() for entry in item.get_submenu().get_children()]
    assert labels == ['85%  text of m0', 'text of m1']
    child = item.get_submenu().get_children()[0].get_child()
    assert child.get_ellipsize() == Pango.EllipsizeMode.END
    assert child.get_max_width_chars() == 40
    assert not item.get_submenu().get_children()[0].get_use_underline()


def test_the_target_menu_has_no_insert_suggestion_without_suggestions(real_tmview):
    _view, textbox = _target_menu_view(real_tmview, qualities=())

    assert _popup(textbox) == []


def test_a_read_only_target_has_no_insert_suggestion(real_tmview):
    # A locked Trados segment.
    _view, textbox = _target_menu_view(real_tmview)
    textbox.set_editable(False)

    assert _popup(textbox) == []


def _select(textbox, start, end):
    buffer = textbox.get_buffer()
    buffer.select_range(buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end))


def _selection(textbox):
    buffer = textbox.get_buffer()
    bounds = buffer.get_selection_bounds() or (buffer.get_iter_at_mark(buffer.get_insert()),) * 2
    return tuple(itr.get_offset() for itr in bounds)


@pytest.mark.parametrize('kept', [(5, 8), (9, 9)])
def test_picking_a_suggestion_inserts_it_where_the_cursor_was(kept, real_tmview):
    # Look-up and Add Term select the word under a right-click while the
    # menu is built: the insert goes where the cursor or selection was.
    inserted = []
    _view, textbox = _target_menu_view(real_tmview, inserted=inserted)
    _select(textbox, *kept)
    _view._keep_target_selection(textbox)  # as 'popup-menu' does
    (item,) = _popup(textbox)
    _select(textbox, 0, 4)

    item.get_submenu().get_children()[1].activate()

    assert inserted == [('m1', textbox)]
    assert _selection(textbox) == kept


def test_a_right_click_keeps_the_selection_for_the_menu(real_tmview):
    _view, textbox = _target_menu_view(real_tmview)
    _select(textbox, 5, 8)
    window = Gtk.Window()
    window.add(textbox)
    window.realize()
    textbox.realize()
    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    event.button.window = textbox.get_window(Gtk.TextWindowType.TEXT)
    event.button.button = 3

    _view._on_target_press(textbox, event)

    assert _view._menu_selection == (textbox, (5, 8))
    window.destroy()


# File > Fetch Suggestions for This File… (#1679)


def test_right_clicking_another_row_while_the_menu_is_open_opens_it_there(monkeypatch, real_tmview):
    # The open menu's grab took that click: it only closed the menu.
    view, popups = _menu_view(monkeypatch, real_tmview)
    _open_menu_on_first_row(view)

    handled = view._match_menu.emit('button-press-event', _button_press(3))
    _process_events()

    assert handled is False  # the menu still closes itself first
    assert len(popups) == 1
    assert view._menu_match['target'] == 'second'
    model, itr = view.tmwindow.treeview.get_selection().get_selected()
    assert model.get_value(itr, 0)['target'] == 'second'


@pytest.mark.parametrize(
    'button, x_root',
    [(1, 110.0), (3, 500.0)],
    ids=['left-click on a row', 'right-click off the suggestions'],
)
def test_other_clicks_while_the_menu_is_open_just_close_it(
    monkeypatch, button, x_root, real_tmview
):
    view, popups = _menu_view(monkeypatch, real_tmview)
    _open_menu_on_first_row(view)

    handled = view._match_menu.emit('button-press-event', _button_press(button, x_root=x_root))
    _process_events()

    assert handled is False
    assert popups == []
    assert view._menu_match['target'] == 'first'


def test_a_right_click_on_the_menu_itself_is_left_to_the_menu(monkeypatch, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)
    _open_menu_on_first_row(view)
    # The menu opened over the suggestions, under the pointer.
    menu_toplevel = SimpleNamespace(get_window=lambda: _screen_area(105, 205, 100, 50))
    monkeypatch.setattr(view._match_menu, 'get_toplevel', lambda: menu_toplevel)

    view._match_menu.emit('button-press-event', _button_press(3))
    _process_events()

    assert popups == []


@pytest.mark.parametrize(
    'drop',
    [
        lambda view: view.display_matches([{'source': 's', 'target': 'new'}]),
        lambda view: view.clear(),
        lambda view: view.hide(),
    ],
    ids=['new suggestions', 'suggestions cleared', 'suggestions hidden'],
)
def test_the_menu_closes_when_its_suggestion_goes(monkeypatch, real_tmview, drop):
    # A reply, or a move to another unit, can come while the menu is open.
    inserted, copied = [], []
    view, _popups = _menu_view(monkeypatch, real_tmview, inserted)
    monkeypatch.setattr(view, 'update_geometry', lambda: None)
    clipboard = SimpleNamespace(set_text=lambda text, length: copied.append(text))
    monkeypatch.setattr(Gtk.Clipboard, 'get', lambda selection: clipboard)
    view._on_treeview_button_press(view.tmwindow.treeview, _button_press(3))
    monkeypatch.setattr(view._match_menu, 'get_visible', lambda: True)
    closed = []
    monkeypatch.setattr(view._match_menu, 'popdown', lambda: closed.append(True))

    drop(view)
    items = _menu_items(view)
    items['_Insert at Cursor'].activate()
    items[GLib.dgettext('gtk30', '_Copy')].activate()

    assert closed == [True]
    assert inserted == []
    assert copied == []


def test_a_menu_reopened_after_new_suggestions_is_for_the_row_under_the_click(
    monkeypatch, real_tmview
):
    view, popups = _menu_view(monkeypatch, real_tmview)
    monkeypatch.setattr(view, 'update_geometry', lambda: None)
    _open_menu_on_first_row(view)
    view._match_menu.emit('button-press-event', _button_press(3))
    # One new suggestion, in the first row, under the click.
    first = Gtk.TreePath.new_from_indices([0])
    monkeypatch.setattr(view.tmwindow.treeview, 'get_path_at_pos', lambda x, y: (first, None, 0, 0))

    view.display_matches([{'source': 's', 'target': 'new'}])
    _process_events()

    assert len(popups) == 1
    assert view._menu_match['target'] == 'new'


def test_a_menu_reopened_after_the_suggestions_went_stays_closed(monkeypatch, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)
    _open_menu_on_first_row(view)
    view._match_menu.emit('button-press-event', _button_press(3))

    view.clear()
    _process_events()

    assert popups == []
    assert view._menu_match is None


def test_suspending_with_the_menu_open_keeps_the_suggestions_hidden(monkeypatch, real_tmview):
    # Closing the menu ends its grab, which reads as the focus coming back.
    view, _popups = _menu_view(monkeypatch, real_tmview)
    view.isvisible, view._may_show_tmwindow = True, True
    view._on_treeview_button_press(view.tmwindow.treeview, _button_press(3))
    shown = [True]
    monkeypatch.setattr(view._match_menu, 'get_visible', lambda: shown[0])

    def popdown():
        shown[0] = False
        view._on_grab_notify_mainwindow(_ACTIVE, True)

    monkeypatch.setattr(view._match_menu, 'popdown', popdown)

    view.suspend()

    assert view.isvisible is False
    assert view._may_show_tmwindow is False


class _FakeGesture:
    def __init__(self, event):
        self.event = event
        self.states = []

    def get_current_sequence(self):
        return None

    def get_last_event(self, sequence):
        return self.event

    def set_state(self, state):
        self.states.append(state)


def test_a_right_click_on_the_suggestions_reported_on_the_main_window_opens_the_menu(
    monkeypatch,
    real_tmview,
):
    # macOS: after a click in the target, the first right-click on the
    # suggestions reached the main window under them.
    view, popups = _menu_view(monkeypatch, real_tmview)
    gesture = _FakeGesture(_button_press(3))

    view._on_mainwindow_pressed(gesture, 1, 5.0, 5.0)

    assert gesture.states == [Gtk.EventSequenceState.CLAIMED]
    assert len(popups) == 1
    assert view._menu_match['target'] == 'second'


@pytest.mark.parametrize(
    'button, x_root', [(1, 110.0), (3, 500.0)], ids=['left-click', 'right-click elsewhere']
)
def test_other_clicks_on_the_main_window_are_left_alone(monkeypatch, button, x_root, real_tmview):
    view, popups = _menu_view(monkeypatch, real_tmview)
    gesture = _FakeGesture(_button_press(button, x_root=x_root))

    view._on_mainwindow_pressed(gesture, 1, 5.0, 5.0)

    assert gesture.states == []
    assert popups == []


def test_the_main_window_sees_presses_before_its_widgets(monkeypatch, real_tmview):
    view, _popups = _menu_view(monkeypatch, real_tmview)
    gesture = view._mainwindow_press

    assert gesture.get_widget() is view.controller.main_controller.view.main_window
    assert gesture.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
    assert gesture.get_button() == 0
