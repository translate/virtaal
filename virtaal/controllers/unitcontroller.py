#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository.GLib import source_remove, timeout_add
from gi.repository.GObject import SignalFlags
from translate.storage import workflow
from translate.storage.workflow import UnitState, Workflow

from virtaal.common import GObjectWrapper

from .basecontroller import BaseController


def _filled_forms(unit):
    """Whether any, and whether every, form of the unit's target has text."""
    forms = unit.target.strings if unit.hasplural() else [unit.target]
    filled = [bool(form) for form in forms]
    return any(filled), all(filled)


def _partial_state(unit):
    """The state for a plural with only some forms translated: the
    format's lowest state between untranslated and translated, or
    None if it has none. Without fuzzy, PO counts it translated and
    msgfmt compiles the empty forms as blank strings."""
    states = [s for s in unit.STATE if workflow.StateEnum.EMPTY < s < workflow.StateEnum.UNREVIEWED]
    return min(states) if states else None


class UnitController(BaseController):
    """Controller for unit-based operations."""

    __gtype_name__ = "UnitController"
    __gsignals__ = {
        'unit-done': (SignalFlags.RUN_FIRST, None, (object, int)),
        'unit-modified': (SignalFlags.RUN_FIRST, None, (object,)),
        'unit-delete-text': (
            SignalFlags.RUN_FIRST,
            None,
            (object, object, object, int, int, object, int),
        ),
        'unit-insert-text': (SignalFlags.RUN_FIRST, None, (object, object, int, object, int)),
        'unit-paste-start': (SignalFlags.RUN_FIRST, None, (object, object, object, int)),
    }

    STATE_TIMEOUT = 200

    # INITIALIZERS #
    def __init__(self, store_controller):
        GObjectWrapper.__init__(self)

        self.current_unit = None
        self.main_controller = store_controller.main_controller
        self.main_controller.unit_controller = self
        self.store_controller = store_controller
        self.store_controller.unit_controller = self
        self.checks_controller = None

        from virtaal.views.unitview import UnitView

        self.view = UnitView(self)
        self.view.connect('delete-text', self._unit_delete_text)
        self.view.connect('insert-text', self._unit_insert_text)
        self.view.connect('paste-start', self._unit_paste_start)
        self.view.connect('modified', self._unit_modified)
        self.view.connect('unit-done', self._unit_done)
        self.view.enable_signals()

        self.store_controller.connect('store-loaded', self._on_store_loaded)
        self.main_controller.connect('controller-registered', self._on_controller_registered)

        self._recreate_workflow = False
        self._unit_state_names = {}
        self._state_timer_active = False
        self._state_timer_id = None

    # ACCESSORS #
    def get_unit_target(self, target_index):
        return self.view.get_target_n(target_index)

    def set_unit_target(self, target_index, value, cursor_pos=-1):
        self.view.set_target_n(target_index, value, cursor_pos)

    # METHODS #
    def get_unit_state_names(self, unit=None):
        self._unit_state_names = {
            # FIXME: choose friendly names
            workflow.StateEnum.EMPTY: _('Untranslated'),
            workflow.StateEnum.NEEDS_WORK: _('Needs work'),
            workflow.StateEnum.REJECTED: _('Rejected'),
            workflow.StateEnum.NEEDS_REVIEW: _('Needs review'),
            workflow.StateEnum.UNREVIEWED: _('Translated'),
            workflow.StateEnum.FINAL: _('Reviewed'),
        }
        return self._unit_state_names

    def set_current_state(self, newstate, from_user=False):
        if isinstance(newstate, workflow.UnitState):
            newstate = newstate.state_value
        if from_user:
            # A deliberate pick, unlike the automatic empty/unreviewed
            # correction - record it as its own undo-able act.
            undo_controller = getattr(self.main_controller, 'undo_controller', None)
            if undo_controller:
                undo_controller.push_state_change(
                    self.current_unit,
                    self.current_unit._current_state,
                    self.current_unit._state_sticky,
                    newstate,
                )
        self.current_unit._current_state = newstate
        if from_user:
            # No need to update the GUI, and we should make the choice sticky
            self.current_unit._state_sticky = True
            self.current_unit._auto_partial = False
        else:
            self.view.update_state(self._state_name(self.current_unit, newstate))
        self.view.update_state_style(newstate)

    def restore_state(self, state, sticky):
        """Reapply a state/stickiness pair from an undo/redo of a
        deliberate set_current_state(from_user=True) - unlike that
        method, never records another undo-able act."""
        self.current_unit._current_state = state
        self.current_unit._state_sticky = sticky
        # Leaving the unit only commits its state when it's modified.
        self.current_unit._modified = True
        self.view.update_state(self._state_name(self.current_unit, state))
        self.view.update_state_style(state)

    def load_unit(self, unit):
        if self.current_unit and self.current_unit is unit:
            return self.view
        self.current_unit = unit
        self.nplurals = self.main_controller.lang_controller.get_target_nplurals()

        unit._modified = False
        if not unit.STATE:
            # If the unit doesn't support states, just skip the state code
            self.view.load_unit(unit)
            return self.view

        # This unit does support states
        state_n, state_id = unit.get_state_n(), unit.get_state_id()
        state_names = self.get_unit_state_names()
        unit._state_sticky = False
        unit._current_state = state_n
        if self._recreate_workflow or True:
            # This will only happen when a document is loaded.
            self._unit_state_names = {}
            # FIXME: The call below is run for the second time, but is necessary
            #        because the names could have changed in the new document :/
            state_names = self.get_unit_state_names()
            if state_names:
                unit._workflow = create_unit_workflow(unit, state_names)
            self._recreate_workflow = False

        if state_names:
            unit._workflow.reset(unit, init_state=state_names[state_id])
            # XXX: we should make 100% sure that .reset() doesn't actually call
            # a set method in the unit, since it might cause a diff or loss of
            # meta-data.
        self.view.load_unit(unit)
        return self.view

    def _unit_delete_text(self, unitview, deleted, parent, offset, cursor_pos, elem, target_num):
        self.emit(
            'unit-delete-text',
            self.current_unit,
            deleted,
            parent,
            offset,
            cursor_pos,
            elem,
            target_num,
        )

    def _unit_insert_text(self, unitview, ins_text, offset, elem, target_num):
        self.emit('unit-insert-text', self.current_unit, ins_text, offset, elem, target_num)

    def _unit_paste_start(self, unitview, old_text, offsets, target_num):
        self.emit('unit-paste-start', self.current_unit, old_text, offsets, target_num)

    def _unit_modified(self, *args):
        self.emit('unit-modified', self.current_unit)
        self.current_unit._modified = True
        if self.current_unit.STATE and not self.current_unit._state_sticky:
            self._start_state_timer()

    def _unit_done(self, widget, unit):
        # The unit's timer correction is made here; the next unit starts
        # its own timer.
        self._stop_state_timer()
        if unit._modified and unit.STATE:
            self._settle_state(unit)

        self.emit('unit-done', unit, unit._modified)
        # let's just clean up a bit:
        del unit._modified
        if unit.STATE:
            del unit._state_sticky
            del unit._current_state

    def _state_timer_expired(self, unit):
        self._state_timer_active = False
        self._state_timer_id = None
        if unit is not self.current_unit:
            return
        self._correct_empty_state(unit)

    def _correct_empty_state(self, unit):
        """Move a unit between EMPTY, a partly translated plural's state
        and UNREVIEWED based on its actual target content right now -
        the automatic half of workflow-state tracking, as opposed to a
        deliberate user pick (see set_current_state()'s own
        from_user/_state_sticky)."""
        some, every = _filled_forms(unit)
        # Its StateEnum step: XLIFF's state="new" is 1, still untranslated.
        state = unit.get_state_id(unit._current_state)
        partial_state = _partial_state(unit)
        # Only a partial state set here is cleared again; a fuzzy from the
        # file stays.
        auto_partial = getattr(unit, '_auto_partial', False) and state == partial_state
        newstate = None
        if every:
            if state == workflow.StateEnum.EMPTY or auto_partial:
                newstate = workflow.StateEnum.UNREVIEWED
        elif some:
            if state == workflow.StateEnum.EMPTY or state >= workflow.StateEnum.UNREVIEWED:
                newstate = partial_state if partial_state is not None else workflow.StateEnum.EMPTY
        elif state != workflow.StateEnum.EMPTY:
            newstate = workflow.StateEnum.EMPTY
        if newstate is None or newstate == state:
            return

        if unit is self.current_unit:
            self.set_current_state(newstate)
        else:
            # Left already: the view shows another unit.
            unit._current_state = newstate
        unit._auto_partial = newstate == partial_state
        undo_controller = getattr(self.main_controller, 'undo_controller', None)
        if undo_controller:
            undo_controller.model.attach_state_after(unit, newstate)

    def _start_state_timer(self):
        if self._state_timer_active:
            return
        self._state_timer_active = True
        self._state_timer_id = timeout_add(
            self.STATE_TIMEOUT, self._state_timer_expired, self.current_unit
        )

    def _stop_state_timer(self):
        if self._state_timer_id is not None:
            source_remove(self._state_timer_id)
            self._state_timer_id = None
        self._state_timer_active = False

    def finish_current_unit(self):
        """Finish the current unit and load it again, as moving to another
        unit and back would - for a move that lands on the same unit."""
        unit = self.current_unit
        if unit is None:
            return
        self.view.emit('unit-done', unit)
        self.current_unit = None
        self.view.unit = None
        self.load_unit(unit)

    def prepare_for_save(self):
        """Finalise outstanding changes to the toolkit store for saving."""
        unit = self.current_unit
        if unit._modified and unit.STATE:
            self._settle_state(unit)

    def _settle_state(self, unit):
        """Write the unit's state, with the state timer's correction
        made now if it hasn't fired yet: the same state however soon
        the unit is left or saved. A state the user chose stands."""
        if not unit._state_sticky:
            self._correct_empty_state(unit)
        self._commit_state(unit)

    def _state_name(self, unit, state_n):
        """The state list's name for state number state_n. A format may
        number states between the StateEnum steps the list is made of:
        XLIFF's needs-review-l10n is 82, in the Needs review step."""
        return self._unit_state_names[unit.get_state_id(state_n)]

    def _commit_state(self, unit):
        """Write the unit's current state to it. The workflow can only
        write a step's own number, so a state number between steps that
        the unit still has (XLIFF's needs-review-l10n or final, or one
        an undo restored) is left as it is."""
        state_n = unit._current_state
        if state_n not in unit.STATE and state_n == unit.get_state_n():
            return
        unit._workflow.set_current_state(self._state_name(unit, state_n))

    # EVENT HANDLERS #
    def _on_controller_registered(self, main_controller, controller):
        if controller is main_controller.lang_controller:
            self.main_controller.lang_controller.connect(
                'source-lang-changed', self._on_language_changed
            )
            self.main_controller.lang_controller.connect(
                'target-lang-changed', self._on_language_changed
            )
        elif controller is main_controller.checks_controller:
            self.checks_controller = controller
        elif controller is main_controller.placeables_controller:
            controller.connect('parsers-changed', self._on_parsers_changed)
            self._on_parsers_changed(controller)

    def _on_language_changed(self, lang_controller, langcode):
        nplurals = lang_controller.get_target_nplurals()
        plurals_changed = nplurals != getattr(self, 'nplurals', None)
        self.nplurals = nplurals
        if hasattr(self, 'view'):
            self.view.update_languages()
            if plurals_changed and self.view.update_plural_forms():
                self.main_controller.store_controller.view._treeview.refresh_current_row()

    def _on_parsers_changed(self, placeables_controller):
        if self.current_unit:
            self.current_unit.rich_source = placeables_controller.apply_parsers(
                self.current_unit.rich_source
            )

    def _on_store_loaded(self, store_controller):
        """Call C{_on_language_changed()} and set flag to recreate workflow.

        If the target language loaded at start-up (from config) is the same
        as that of the first opened file, C{self.view.update_languages()} is
        not called, because the L{LangController}'s C{"target-lang-changed"}
        signal is never emitted, because the language has not really
        changed.

        This event handler ensures that it is loaded. As a side-effect,
        C{self.view.update_languages()} is called twice if language before
        and after a store load is different. But we'll just have to live
        with that."""
        self._on_language_changed(
            self.main_controller.lang_controller,
            self.main_controller.lang_controller.target_lang.code,
        )
        self._recreate_workflow = True


def create_unit_workflow(unit, state_names):
    """Copied from the toolkit for Py3 compatibility

    See translate.storage.workflow::create_unit_workflow()."""
    wf = Workflow(unit)

    state_info = list(unit.STATE.items())
    state_info.sort(key=lambda x: x[0])

    init_state, prev_state = None, None
    for state_id, state_range in state_info:
        if state_range[0] < 0:
            continue
        state_name = state_names[state_id]
        # We use the low end value below, because the range is closed there
        state = UnitState(state_name, state_range[0])
        wf.add_state(state)

        # Use the first non-negative state as the initial state...
        if init_state is None and state_range[0] >= 0:
            init_state = state

        if prev_state:
            wf.add_edge(prev_state, state_name)
        prev_state = state_name

    if init_state:
        wf.set_initial_state(init_state)

    return wf
