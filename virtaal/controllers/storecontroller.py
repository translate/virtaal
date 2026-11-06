#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
from contextlib import contextmanager

from gi.repository import GObject
from translate.convert.factory import UnsupportedConversionError

from virtaal.common import GObjectWrapper

from .basecontroller import BaseController


class StoreController(BaseController):
    """The controller for all store-level activities."""

    __gtype_name__ = 'StoreController'
    __gsignals__ = {
        'store-loaded': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'store-saved': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'store-closed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        # The workflow state stats (store.stats) changed.
        'stats-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        # The quality check failures (store.checks) changed.
        'checks-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    arrival = None
    """How the cursor is being moved, while it is: 'commit' (Enter and the
        like), 'step' (a navigation key), 'click', 'jump' (to a search
        match, the first or last unit, or a new mode) or 'typing' (a search
        being typed). See arriving()."""

    # INITIALIZERS #
    def __init__(self, main_controller):
        GObjectWrapper.__init__(self)

        self.main_controller = main_controller
        self.main_controller.store_controller = self
        self._unit_controller = None  # This is set by UnitController itself when it is created

        self.cursor = None
        self.handler_ids = {}
        self._modified = False
        self._loading_store = False
        self.project = None
        self.store = None
        # The path the open store was read from, or None if it can't be
        # read again (a temporary file).
        self.opened_filename = None
        self._view = None

        self._controller_register_id = self.main_controller.connect(
            'controller-registered', self._on_controller_registered
        )

    def destroy(self):
        if self.project:
            del self.project

    @contextmanager
    def arriving(self, kind):
        """Mark the cursor moves made inside as arrivals of kind."""
        previous, self.arrival = self.arrival, kind
        try:
            yield
        finally:
            self.arrival = previous

    # ACCESSORS #

    def _getview(self):
        if not self._view:
            from virtaal.views.storeview import StoreView

            self._view = StoreView(self)
        return self._view

    view = property(_getview)

    def get_nplurals(self, store=None):
        if not store:
            store = self.store
        return store and store.nplurals or 0

    def get_bundle_filename(self):
        """Returns the file name of the bundle archive, if we are working with one."""
        if self.project:
            from virtaal.support.bundleprojstore import BundleProjectStore

            if isinstance(self.project.store, BundleProjectStore):
                return self.project.store.zip.filename
        return None

    def get_store(self):
        return self.store

    def get_store_filename(self):
        """Returns a display-friendly string representing the current open
        store's file name. If a bundle is currently open, this method will
        return a file name in the format "bundle.zip:some_file.xlf"."""
        store = self.get_store()
        if not store:
            return ''
        filename = ''
        if self.project:
            from virtaal.support.bundleprojstore import BundleProjectStore

            if isinstance(self.project.store, BundleProjectStore):
                # This should always be the case
                filename = self.project.store.zip.filename + ':'
                projfname = self.project.get_proj_filename(store.get_filename())
                _dir, projfname = os.path.split(projfname)
                filename += projfname
        else:
            filename += store.get_filename()
        return filename

    def can_binary_export(self):
        """Whether the open file is a Gettext PO file outside a bundle, the
        only kind L{MainController.binary_export()} compiles."""
        if self.get_bundle_filename() is not None:
            return False
        return self.get_store_filename().endswith(('.po', '.po.bz2', '.po.gz'))

    def get_store_checker(self):
        store = self.get_store()
        if not store:
            raise ValueError('No store to get checker from')
        return store.get_checker()

    def get_store_stats(self):
        store = self.get_store()
        if not store:
            raise ValueError('No store to get checker from')
        return store.stats

    def get_store_checks(self):
        store = self.get_store()
        if not store:
            raise ValueError('No store to get checker from')
        return store.checks

    def get_unit_celleditor(self, unit):
        """Load the given unit in via the C{UnitController} and return
        the C{Gtk.CellEditable} it creates."""
        return self.unit_controller.load_unit(unit)

    def is_modified(self):
        return self._modified

    def set_modified(self, value):
        """Set the modified flag, also updating set_saveable()."""
        self._modified = value
        self.main_controller.set_saveable(value)

    def _get_unitcontroller(self):
        return self._unit_controller

    def _set_unitcontroller(self, unitcont):
        """@type unitcont: UnitController"""
        if self.unit_controller:
            for key in ('unitview.unit-modified', 'unitview.unit-done'):
                if key in self.handler_ids:
                    self.unit_controller.disconnect(self.handler_ids.pop(key))
        self._unit_controller = unitcont
        self.handler_ids['unitview.unit-modified'] = self.unit_controller.connect(
            'unit-modified', self._unit_modified
        )
        # A unit's workflow state is only written to it once it is done.
        self.handler_ids['unitview.unit-done'] = self.unit_controller.connect(
            'unit-done', self._unit_done
        )

    unit_controller = property(_get_unitcontroller, _set_unitcontroller)

    # METHODS #
    def select_unit(self, unit, force=False):
        """Select the specified unit and scroll to it.
        Note that, because we change units via the cursor, the unit to
        select must be valid according to the cursor."""
        if self.cursor.deref() is unit:
            # Unit is already selected; no need to do more work
            return

        i = self.store.index_of(unit)
        if i is None:
            import logging

            logging.debug('Unit not found: %r' % (unit,))
            i = 0

        if force:
            self.cursor.force_index(i)
        else:
            self.cursor.index = i

    def _open_bundle(self, filename):
        import logging

        from virtaal.models.storemodel import StoreModel
        from virtaal.support import bundleprojstore
        from virtaal.support.project import Project

        project = Project(bundleprojstore.BundleProjectStore(filename))

        if not len(project.store.transfiles):
            if not len(project.store.sourcefiles):
                raise bundleprojstore.InvalidBundleError(
                    'No source or translatable files in bundle'
                )
            transfile, _fname = project.convert_forward(project.store.sourcefiles[0])
            transfile.close()

        # Opens the first translatable file; with several, the user should pick.
        with project.get_file(project.store.transfiles[0]) as transfile:
            logging.info('Editing translation file %s:%s' % (filename, project.store.transfiles[0]))
            store = StoreModel(transfile, self)
        # Only a bundle that opened replaces the file open before it.
        self.project, self.real_filename, self.store = project, transfile.name, store

    def _open_plain(self, filename):
        from virtaal.models.storemodel import StoreModel

        self.store = StoreModel(filename, self)
        # A bundle opened before this file isn't the one being edited now,
        # unless this is its own working copy, reopened by revert_file().
        if self.project is not None and filename != self.real_filename:
            del self.project
            self.project = None

    def _rename_pot_template(self, filename, force_saveas):
        import re

        pot_re = re.compile(r"\.pot(\.gz|\.bz2)?$")
        if pot_re.search(filename):
            force_saveas = True
            filename = pot_re.sub('.po', filename)
            self.store._trans_store.filename = filename
        return filename, force_saveas

    def _is_readonly(self, filename):
        """Whether the file actually opened (the bundle itself for a
        .zip, not its extracted temp copy) can't be written to."""
        return os.path.isfile(filename) and not os.access(filename, os.W_OK)

    def open_file(self, filename, forget_dir=False):
        extension = filename.split(os.extsep)[-1]
        force_saveas = False
        readonly = self._is_readonly(filename)
        if extension == 'zip':
            self._open_bundle(filename)
        else:
            self._open_plain(filename)
        # A bundle's working copy, reopened by revert_file(), is the bundle.
        opened = filename if extension == 'zip' else self.get_bundle_filename() or filename
        self.opened_filename = None if forget_dir else os.path.abspath(opened)

        if len(self.store.get_units()) < 1:
            # clean up, otherwise self.store still contains the store
            self.close_file()
            raise ValueError('The file contains nothing to translate.')

        self._modified = False

        # if file is a template, force saveas
        filename, force_saveas = self._rename_pot_template(filename, force_saveas)

        # a read-only file also forces saveas (#517), but unlike a
        # template it's unexpected, so it gets a notice too
        if readonly:
            force_saveas = True

        # forgetting the directory only makes sense if we force save as
        if force_saveas and forget_dir:
            filename = os.path.split(filename)[1]
            self.store._trans_store.filename = filename

        self.main_controller.set_force_saveas(force_saveas)
        self.main_controller.set_saveable(self._modified)

        if readonly:
            self.main_controller.view.show_read_only_notice()
        else:
            self.main_controller.view.hide_read_only_notice()

        from .cursor import Cursor

        self.cursor = Cursor(self.store, self.store.stats['total'], circular=False)

        self.view.load_store(self.store)
        self.view.show()

        self._emit_store_loaded()

    def _emit_store_loaded(self):
        # Languages filled in on load (see LanguageController) aren't user edits.
        self._loading_store = True
        try:
            self.emit('store-loaded')
        finally:
            self._loading_store = False

    def _unsaved_files(self):
        """(store model, original file, bundle member or None, source
        language, target language) for each open file with unsaved
        changes."""
        if not (self.store and self.is_modified()):
            return []
        filename, member = self.store.get_filename(), None
        bundle = self.get_bundle_filename()
        if bundle:
            filename = bundle
            member = self.project.get_proj_filename(self.store.get_filename())
        lang_controller = getattr(self.main_controller, 'lang_controller', None)

        def language(get_language, chosen):
            # The file's own, else the pair chosen in the window.
            try:
                return get_language() or getattr(chosen, 'code', None)
            except Exception:
                return getattr(chosen, 'code', None)

        source_lang = language(
            self.store.get_source_language, getattr(lang_controller, 'source_lang', None)
        )
        target_lang = language(
            self.store.get_target_language, getattr(lang_controller, 'target_lang', None)
        )
        return [(self.store, filename, member, source_lang, target_lang)]

    def save_unsaved_copies(self):
        """Write each open file's unsaved edits to a new file under the
        config directory's "unsaved" folder, with a .json note of where
        it came from, leaving the real files as they are. Returns whether
        every file with unsaved edits now has a copy."""
        import logging

        try:
            files = self._unsaved_files()
            if files:
                self.unit_controller.prepare_for_save()
        except Exception:
            logging.exception("Couldn't prepare the unsaved changes for copying")
            return False
        kept = True
        for store, filename, member, source_lang, target_lang in files:
            try:
                copy, note = _write_unsaved_copy(store, filename, member, source_lang, target_lang)
            except Exception:
                logging.exception("Couldn't keep a copy of the unsaved changes to %s", filename)
                kept = False
                continue
            logging.warning(
                "Quitting on a signal: unsaved changes to %s kept in %s (details in %s), "
                "the file itself is unchanged",
                filename,
                copy,
                note,
            )
        return kept

    def save_file(self, filename=None):
        self.unit_controller.prepare_for_save()
        if self.project is None:
            self.store.save_file(
                filename
            )  # store.save_file() will raise an appropriate exception if necessary
        else:
            # self.store is a temporary copy; filename names the bundle.
            self.store.save_file()

            proj_fname = self.project.get_proj_filename(self.real_filename)
            bundle = filename and self.get_bundle_filename()
            save_as = bool(bundle) and os.path.abspath(filename) != os.path.abspath(bundle)
            with open(self.real_filename, 'rb') as infile:
                if save_as:
                    # Save As leaves the opened bundle as it was.
                    self.project.store.stage_file(proj_fname, infile)
                else:
                    self.project.update_file(proj_fname, infile)
            try:
                outputfile, _fname = self.project.convert_forward(proj_fname, overwrite_output=True)
                outputfile.close()
            except UnsupportedConversionError:
                pass
            self.project.save(filename)
        # The file is written: a failure from here on is not a failed save.
        for step in (
            lambda: self.set_modified(False),
            lambda: self.main_controller.view.hide_read_only_notice(),
            self._mark_undo_clean,
            lambda: self.emit('stats-changed'),
            lambda: self.emit('store-saved'),
        ):
            try:
                step()
            except Exception:
                import logging

                logging.exception('StoreController.save_file(): after the write')

    def _mark_undo_clean(self):
        # Unlike open_file()/close_file(), a save doesn't clear the undo
        # stack, so it needs its own explicit clean-point mark. The undo
        # controller is created after start-up opens a file, and starts clean.
        undo_controller = self.main_controller.undo_controller
        if undo_controller is not None:
            undo_controller.model.mark_clean()

    def binary_export(self, filename):
        from translate.tools.pocompile import POCompile

        compiler = POCompile()
        with open(filename, 'wb') as binary_output:
            binary_output.write(compiler.convertstore(self.store._trans_store))

    def close_file(self):
        del self.project
        self.project = None
        self.store = None
        self.set_modified(False)
        self.main_controller.view.hide_read_only_notice()
        self.view.hide()  # This MUST be called BEFORE `self.cursor = None`
        self.emit(
            'store-closed'
        )  # This should be emitted BEFORE `self.cursor = None` to allow any other modules to disconnect from the cursor
        self.cursor = None
        import gc

        gc.collect()

    def revert_file(self):
        self.open_file(self.store.filename)

    def update_file(self, filename):
        if not self.store:
            raise ValueError('No file is open to update.')

        from translate.storage import factory

        template = factory.getobject(filename)
        if not any(unit.istranslatable() for unit in template.units):
            raise ValueError('The file contains nothing to translate.')

        # Let's entirely clear things in the view to ensure that no signals
        # are still attached to old models before we start changing things. See
        # bug 1854.
        self.view.load_store(None)
        try:
            self.store.update_file(filename)
        except Exception:
            index = self.cursor.index
            self.view.load_store(self.store)
            self.view.show()
            self.cursor.force_index(index)
            raise

        self._modified = True
        self.main_controller.set_saveable(self._modified)
        # Don't force Save As (#3808) - the file already has a real path.

        from .cursor import Cursor

        self.cursor = Cursor(self.store, self.store.stats['total'], circular=False)

        self.view.load_store(self.store)
        self.view.show()

        self.emit('store-loaded')

    def update_store_checks(self, **kwargs):
        """Shortcut to C{StoreModel.update_stats()}"""
        store = self.get_store()
        if not store:
            raise ValueError('No store to get checker from')
        return store.update_checks(**kwargs)

    def compare_stats(self, oldstats, newstats):
        def counts(stats):
            result = {state: len(stats[state]) for state in ('translated', 'fuzzy', 'untranslated')}
            result['total'] = sum(result.values())
            return result

        self.main_controller.show_template_update_notice(
            # l10n: this refers to updating a file to a new template (POT file)
            _("File Updated"),
            counts(oldstats),
            counts(newstats),
        )

    # EVENT HANDLERS #
    def _on_controller_registered(self, main_controller, controller):
        if controller is main_controller.lang_controller:
            controller.connect('source-lang-changed', self._on_source_lang_changed)
            controller.connect('target-lang-changed', self._on_target_lang_changed)
        elif controller is main_controller.checks_controller:
            controller.connect('unit-checked', self._on_unit_checked)
        else:
            return
        if main_controller.lang_controller and main_controller.checks_controller:
            main_controller.disconnect(self._controller_register_id)

    def _on_source_lang_changed(self, _sender, langcode):
        if self.store.set_source_language(langcode) and not self._loading_store:
            self.set_modified(True)

    def _on_target_lang_changed(self, _sender, langcode):
        if self.store.set_target_language(langcode) and not self._loading_store:
            self.set_modified(True)

    def _unit_done(self, _unit_controller, unit, modified):
        self.update_unit_stats(unit, modified)

    def update_unit_stats(self, unit, modified=True):
        """Move C{unit} to the stats lists for its current state and, if
        C{modified}, recheck it."""
        if self.store is None or not self.store.stats:
            return
        index = self.store.index_of(unit)
        if index is None:
            return
        if self.store.update_unit_stats(index):
            self.emit('stats-changed')
        if modified and self.store.update_unit_checks(index):
            self.emit('checks-changed')

    def _on_unit_checked(self, _checks_controller, unit, checker, failures):
        # Keep store.checks in step with the checks shown while typing.
        if self.store is None or not getattr(unit, '_modified', False):
            return
        if checker is not self.store.get_checker():
            return
        index = self.store.index_of(unit)
        if index is not None and self.store.update_unit_checks(index, failures):
            self.emit('checks-changed')

    def _unit_modified(self, emitter, unit):
        # Guard against a late "modified" signal from a just-closed or
        # just-replaced file's teardown - both no file open at all, and
        # a unit belonging to a store that's since been replaced.
        if self.store is None:
            return
        if self.store.index_of(unit) is None:
            return
        self.set_modified(True)


def _filename_part(text, default):
    """text as a safe part of a file name: no path separators or dots."""
    import re

    return re.sub(r'[^\w@+-]+', '_', text or '').strip('_') or default


def _write_unsaved_copy(store, filename, member, source_lang, target_lang):
    """Write store to a new file under the config directory's "unsaved"
    folder, named <time>-<target language>-<file name>, and a .json note
    beside it. Returns both paths."""
    import time

    from virtaal.common import pan_app

    name = os.path.basename(member or filename or 'untitled')
    # write_copy() doesn't compress.
    for suffix in ('.gz', '.bz2'):
        name = name.removesuffix(suffix)
    stem, ext = os.path.splitext(name)
    folder = os.path.join(pan_app.get_config_dir(), 'unsaved')
    os.makedirs(folder, mode=0o700, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    prefix = '%s-%s-%s' % (
        stamp,
        _filename_part(target_lang, 'und'),
        _filename_part(stem, 'untitled'),
    )
    ext = '.' + _filename_part(ext[1:], 'txt') if ext else ''
    for n in range(1, 1000):
        path = os.path.join(folder, prefix + ('-%d' % n if n > 1 else '') + ext)
        try:
            # Entered with `with copy:` below once a free name is found.
            copy = open(path, 'xb')  # noqa: SIM115
        except FileExistsError:
            continue
        break
    else:
        raise FileExistsError(path)
    try:
        with copy:
            store.write_copy(copy)
    except Exception:
        os.remove(path)
        raise
    note = path + '.json'
    try:
        _write_note(
            note,
            {
                'file': os.path.abspath(filename) if filename else None,
                'bundle_member': member,
                'source_language': source_lang,
                'target_language': target_lang,
                'format': store.get_store_type(),
                'extension': os.path.splitext(name)[1],
                'time': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            },
        )
    except Exception:
        os.remove(path)
        raise
    return path, note


def _write_note(note, details):
    import json

    with open(note, 'x', encoding='utf-8') as f:
        try:
            json.dump(details, f, ensure_ascii=False, indent=1)
        except Exception:
            f.close()
            os.remove(note)
            raise
