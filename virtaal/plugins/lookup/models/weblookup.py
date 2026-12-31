#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import re
from os import path
from urllib import parse

from gi.repository import Gtk, Pango

from virtaal.common import pan_app
from virtaal.plugins.lookup.models.baselookupmodel import BaseLookupModel
from virtaal.views.baseview import BaseView, run_dialog
from virtaal.views.widgets.util import entry_value, keep_one_line

_PLACEHOLDER_RE = re.compile(r'%%|%\((query|querylang|nonquerylang|srclang|tgtlang)\)s')
_LANG_PLACEHOLDERS = ('querylang', 'nonquerylang', 'srclang', 'tgtlang')
_LANG_CODE_RE = re.compile(r'[A-Za-z0-9_@-]+\Z')
_SITE_RE = re.compile(r'([A-Za-z][A-Za-z0-9+.-]*:)?(?://)?([^/?#]*)')
# What a % in a look-up URL can start: a placeholder, %% or a URL escape such as %20.
_VALID_PERCENT_RE = re.compile(_PLACEHOLDER_RE.pattern + r'|%[0-9A-Fa-f]{2}')


def _fill_url(url, values):
    """Replace the C{%(name)s} placeholders (and C{%%}) in a look-up URL,
    leaving any other C{%}, such as C{%20}, as it is (#4350)."""
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)] if m.group(1) else '%', url)


def _languages_used(url):
    return {m.group(1) for m in _PLACEHOLDER_RE.finditer(url)} & set(_LANG_PLACEHOLDERS)


def _site(url):
    """The scheme and host part of a URL (a scheme-less one too)."""
    return _SITE_RE.match(url).groups()


def _same_site(template, url, values):
    """Whether the filled C{url} has the scheme and host its C{template}
    gives, so no substituted value moved them."""
    expected = tuple(_fill_url(part or '', values) for part in _site(template))
    return tuple(part or '' for part in _site(url)) == expected


def _slugify(display_name):
    """A stable id derived from a user's own typed name, so they're
    never asked for one directly - "My Site" -> "my_site"."""
    return '_'.join(display_name.split()).lower()


# Reserved for built-in look-ups, whose name and URL always come from
# the code - only their enabled state is saved.
BUILTIN_PREFIX = 'virtaal-'


def is_builtin(urlinfo):
    return urlinfo.get('id', '').startswith(BUILTIN_PREFIX)


def _without_scheme(url):
    return url.split('://', 1)[-1]


# The built-in look-ups on a Wikimedia wiki, and the wiki's name in the
# asset manifest's 'wikis' section.
WIKI_LOOKUPS = {'virtaal-wikipedia': 'wikipedia', 'virtaal-wiktionary': 'wiktionary'}


def read_wikis(section):
    """{wiki: (subdomains, aliases)} from the asset manifest's 'wikis'
    section (#4877): each wiki's open language subdomains, and the
    language codes whose subdomain isn't their base language (nb: no).
    A wiki whose entry is of any other shape is left out."""
    wikis = {}
    if not isinstance(section, dict):
        return wikis
    for wiki, entry in section.items():
        subdomains = entry.get('subdomains') if isinstance(entry, dict) else None
        if (
            not isinstance(subdomains, list)
            or not subdomains
            or not all(isinstance(s, str) for s in subdomains)
        ):
            continue
        aliases = entry.get('aliases')
        if not isinstance(aliases, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in aliases.items()
        ):
            aliases = {}
        wikis[wiki] = (frozenset(subdomains), aliases)
    return wikis


def wiki_subdomain(code, aliases):
    """The subdomain of the wiki in language C{code}: its alias, or the
    code without region or variant (pt_BR: pt, ca@valencia: ca)."""
    code = code.lower().replace('-', '_')
    base = re.split('[_@]', code)[0]
    return aliases.get(code) or aliases.get(base) or base


class LookupModel(BaseLookupModel):
    """Look-up the selected string on the web."""

    __gtype_name__ = 'WebLookupModel'
    # (fetched, read_wikis()) of the asset manifest; see _wiki_lists().
    _wikis = None
    # l10n: plugin name
    display_name = _('Web Look-up')
    description = _('Look-up the selected text on a web site')

    URLDATA = [
        {
            'id': 'virtaal-google',
            'display_name': _('Google'),
            'url': 'https://www.google.com/search?q=%(query)s',
            'quoted': True,
            'enabled': True,
        },
        {
            'id': 'virtaal-wikipedia',
            'display_name': _('Wikipedia'),
            'url': 'https://%(querylang)s.wikipedia.org/wiki/%(query)s',
            'quoted': False,
            'enabled': True,
        },
        {
            'id': 'virtaal-wiktionary',
            'display_name': _('Wiktionary'),
            'url': 'https://%(querylang)s.wiktionary.org/wiki/%(query)s',
            'quoted': False,
            'enabled': True,
        },
        # Redundant with Google for the search-engine case - shipped
        # disabled rather than left out entirely, so enabling one is a
        # checkbox away instead of needing to know the URL to add it
        # by hand.
        {
            'id': 'virtaal-bing',
            'display_name': _('Bing'),
            'url': 'https://www.bing.com/search?q=%(query)s',
            'quoted': True,
            'enabled': False,
        },
        {
            'id': 'virtaal-yahoo',
            'display_name': _('Yahoo'),
            'url': 'https://search.yahoo.com/search?p=%(query)s',
            'quoted': True,
            'enabled': False,
        },
    ]
    """A list of dictionaries containing data about each URL:
    * C{id}: A stable, untranslated identifier - used as the saved
        config's own key instead of C{display_name}, which changes
        with the UI language. A built-in's starts with C{BUILTIN_PREFIX};
        a user's own custom entry's is derived from its name.
    * C{display_name}: The name that will be shown in the context menu
    * C{url}: The actual URL that will be queried. See below for template
        variables.
    * C{quoted}: Whether or not the query string should be put in quotes (").
    * C{enabled}: Whether this look-up is offered at all.

    Valid template variables in 'url' fields are:
    * C{%(query)s}: The selected text that makes up the look-up query.
    * C{%(querylang)s}: The language of the query string (one of C{%(srclang)s}
        or C{%(tgtlang)s}).
    * C{%(nonquerylang)s}: The source- or target language which is B{not} the
        language that the query (selected text) is in.
    * C{%(srclang)s}: The currently selected source language.
    * C{%(tgtlang)s}: The currently selected target language.
    """

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        self.controller = controller
        self.internal_name = internal_name

        self.configure_func = self.configure
        self.urldata_file = path.join(pan_app.get_config_dir(), "weblookup.ini")

        self._load_urldata()

    def _load_urldata(self):
        defaults = {d['id']: d for d in type(self).URLDATA}
        enabled = {}
        custom = []
        for u in pan_app.load_config(self.urldata_file).values():
            u['enabled'] = u.get('enabled', 'True') == 'True'
            builtin_id = self._builtin_id(u, defaults)
            if builtin_id:
                enabled[builtin_id] = u['enabled']
            # A virtaal- id matching no default was dropped from the code.
            elif not is_builtin(u):
                if not u.get('display_name') or not u.get('url'):
                    # Not something Virtaal saved (#4340).
                    logging.warning(
                        "Ignoring a web look-up in %s without a name or URL: %r",
                        self.urldata_file,
                        u,
                    )
                    continue
                u['quoted'] = u.get('quoted') == 'True'
                u.setdefault('id', _slugify(u['display_name']))
                custom.append(u)
        builtins = [dict(d, enabled=enabled.get(d['id'], d['enabled'])) for d in type(self).URLDATA]
        self.URLDATA = builtins + custom

    @staticmethod
    def _builtin_id(saved, defaults):
        """The built-in id a saved entry belongs to, or C{None} if custom.

        A bare id (1.0.0-beta3: C{google}) or no id (older) only
        counts if the URL is still the built-in's own, over either
        http or https."""
        saved_id = saved.get('id')
        if saved_id in defaults:
            return saved_id
        for d in defaults.values():
            if _without_scheme(saved.get('url', '')) != _without_scheme(d['url']):
                continue
            if saved_id is None or BUILTIN_PREFIX + saved_id == d['id']:
                return d['id']
        return None

    def _wiki_lists(self):
        """read_wikis() of the cached asset manifest: read at the first
        look-up (it takes tens of milliseconds) and again only once the
        manifest has been fetched since."""
        fetched = pan_app.settings.general.get('assets_manifest_fetched')
        if self._wikis is None or self._wikis[0] != fetched:
            from virtaal.support.asset_manifest import AssetManifest

            manifest = AssetManifest(config_dir=pan_app.get_config_dir())
            self._wikis = (fetched, read_wikis(manifest.section('wikis')))
        return self._wikis[1]

    # METHODS #
    def configure(self, parent):
        configure_dialog = WebLookupConfigDialog(parent.get_toplevel())
        configure_dialog.urldata = self.URLDATA
        configure_dialog.run()
        self.URLDATA = configure_dialog.urldata
        self._save_urldata()

    def create_menu_items(self, query, role, srclang, tgtlang, textbox):
        querylang = role == 'source' and srclang or tgtlang
        nonquerylang = role != 'source' and srclang or tgtlang
        query = parse.quote(query.encode('utf-8'))
        langs = {
            'querylang': querylang,
            'nonquerylang': nonquerylang,
            'srclang': srclang,
            'tgtlang': tgtlang,
        }
        invalid = {name for name, code in langs.items() if not _LANG_CODE_RE.match(code or '')}
        codes = {name: code or '' for name, code in langs.items()}
        langs = {name: parse.quote(code, safe='') for name, code in codes.items()}
        items = []
        for urlinfo in self.URLDATA:
            if not urlinfo.get('enabled', True):
                continue
            if invalid & _languages_used(urlinfo['url']):
                logging.info(
                    "Not offering web look-up %r for language codes %r, %r",
                    urlinfo['display_name'],
                    srclang,
                    tgtlang,
                )
                continue
            uquery = query
            if 'quoted' in urlinfo and urlinfo['quoted']:
                uquery = '"' + uquery + '"'

            values = dict(langs, query=uquery)
            wiki = WIKI_LOOKUPS.get(urlinfo.get('id'))
            if wiki is not None:
                subdomains, aliases = self._wiki_lists().get(wiki, (None, {}))
                wiki_codes = {name: wiki_subdomain(code, aliases) for name, code in codes.items()}
                needed = {wiki_codes[name] for name in _languages_used(urlinfo['url'])}
                if subdomains is not None and not needed <= subdomains:
                    logging.info(
                        "Not offering web look-up %r: no %s in %s",
                        urlinfo['display_name'],
                        wiki,
                        ', '.join(sorted(needed - subdomains)),
                    )
                    continue
                values.update(
                    (name, parse.quote(code, safe='')) for name, code in wiki_codes.items()
                )
            lookup_str = _fill_url(urlinfo['url'], values)
            if not _same_site(urlinfo['url'], lookup_str, values):
                logging.warning(
                    "Not offering web look-up %r: %s is not on the site of %s",
                    urlinfo['display_name'],
                    lookup_str,
                    urlinfo['url'],
                )
                continue
            i = Gtk.MenuItem(label=urlinfo['display_name'])
            i.connect('activate', self._on_lookup, lookup_str)
            items.append(i)
        return items

    def _save_urldata(self):
        # Keyed by id, not display_name - the section name must stay
        # stable across a UI language change, unlike the translated
        # display_name. A built-in only saves what the user controls.
        config = {}
        for u in self.URLDATA:
            if is_builtin(u):
                config[u['id']] = {'id': u['id'], 'enabled': u['enabled']}
            else:
                config[u.get('id', _slugify(u['display_name']))] = u
        pan_app.save_config(self.urldata_file, config)

    def destroy(self):
        self._save_urldata()

    # SIGNAL HANDLERS #
    def _on_lookup(self, menuitem, url):
        from virtaal.support.openmailto import open

        open(url)


class WebLookupConfigDialog:
    """Dialog manages the URLs used by the web look-up plug-in."""

    COL_ENABLED, COL_NAME, COL_URL, COL_QUOTE, COL_DATA = range(5)

    # INITIALIZERS #
    def __init__(self, parent):
        self.gui = BaseView.load_builder_file(
            ["virtaal", "virtaal.ui"], root='WebLookupManager', domain='virtaal'
        )

        self._get_widgets()
        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent)
            self.dialog.set_icon(parent.get_toplevel().get_icon())

        already_initialized = bool(self.tvw_urls.get_columns())
        if not already_initialized:
            self._init_widgets()
            self._init_treeview()
        self.lst_urls = self.tvw_urls.get_model()

    def _get_widgets(self):
        widget_names = ('btn_url_add', 'btn_url_remove', 'tvw_urls')

        for name in widget_names:
            setattr(self, name, self.gui.get_object(name))

        self.dialog = self.gui.get_object('WebLookupManager')
        self.add_dialog = WebLookupAddDialog(self.dialog)

    def _init_treeview(self):
        # The .ui file marks this focusable, swallowing Tab/Down meant
        # for the treeview inside it.
        self.tvw_urls.get_parent().set_can_focus(False)

        self.lst_urls = Gtk.ListStore(bool, str, str, bool, object)
        self.tvw_urls.set_model(self.lst_urls)

        cell = Gtk.CellRendererToggle()
        cell.set_radio(False)
        cell.connect('toggled', self._on_enabled_toggled)
        # l10n: Whether this look-up is offered at all
        col = Gtk.TreeViewColumn(_('Enabled'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'active', self.COL_ENABLED)
        self.tvw_urls.append_column(col)

        cell = Gtk.CellRendererText()
        col = Gtk.TreeViewColumn(_('Name'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', self.COL_NAME)
        col.props.resizable = True
        col.set_sort_column_id(1)
        self.tvw_urls.append_column(col)

        cell = Gtk.CellRendererText()
        cell.props.ellipsize = Pango.EllipsizeMode.MIDDLE
        col = Gtk.TreeViewColumn(_('URL'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', self.COL_URL)
        col.props.resizable = True
        col.set_expand(True)
        col.set_sort_column_id(2)
        self.tvw_urls.append_column(col)

        cell = Gtk.CellRendererToggle()
        cell.set_radio(False)
        cell.connect('toggled', self._on_quote_toggled)
        # l10n: Whether the selected text should be surrounded by "quotes"
        col = Gtk.TreeViewColumn(_('Quote Query'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'active', self.COL_QUOTE)
        col.set_cell_data_func(cell, self._lock_builtin_cell)
        self.tvw_urls.append_column(col)

        self.tvw_urls.get_selection().connect('changed', self._on_selection_changed)

    def _init_widgets(self):
        self.btn_url_add.connect('clicked', self._on_add_clicked)
        self.btn_url_remove.connect('clicked', self._on_remove_clicked)

    # ACCESSORS #
    def _get_urldata(self):
        return [row[self.COL_DATA] for row in self.lst_urls]

    def _set_urldata(self, value):
        self.lst_urls.clear()
        for url in value:
            self.lst_urls.append(
                (url.get('enabled', True), url['display_name'], url['url'], url['quoted'], url)
            )

    urldata = property(_get_urldata, _set_urldata)

    # METHODS #
    def run(self, parent=None):
        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent)

        run_dialog(self.dialog)
        self.dialog.hide()

    # SIGNAL HANDLERS #
    def _lock_builtin_cell(self, column, cell, model, it, data=None):
        cell.set_sensitive(not is_builtin(model[it][self.COL_DATA]))

    def _on_add_clicked(self, button):
        url = self.add_dialog.run({u['id'] for u in self.urldata if 'id' in u})
        if url is None:
            return
        self.lst_urls.append((url['enabled'], url['display_name'], url['url'], url['quoted'], url))

    def _on_remove_clicked(self, button):
        model, it = self.tvw_urls.get_selection().get_selected()
        if it is None or is_builtin(model[it][self.COL_DATA]):
            return
        model.remove(it)

    def _on_selection_changed(self, selection):
        model, it = selection.get_selected()
        self.btn_url_remove.set_sensitive(
            it is not None and not is_builtin(model[it][self.COL_DATA])
        )

    def _on_enabled_toggled(self, cell, path):
        new_value = not self.lst_urls[path][self.COL_ENABLED]
        self.lst_urls[path][self.COL_ENABLED] = new_value
        self.lst_urls[path][self.COL_DATA]['enabled'] = new_value

    def _on_quote_toggled(self, cell, path):
        if is_builtin(self.lst_urls[path][self.COL_DATA]):
            return
        new_value = not self.lst_urls[path][self.COL_QUOTE]
        self.lst_urls[path][self.COL_QUOTE] = new_value
        self.lst_urls[path][self.COL_DATA]['quoted'] = new_value


class WebLookupAddDialog:
    """The dialog used to add URLs for the web look-up plug-in."""

    # INITIALIZERS #
    def __init__(self, parent):
        self.gui = BaseView.load_builder_file(
            ["virtaal", "virtaal.ui"], root='WebLookupAdd', domain='virtaal'
        )
        self._get_widgets()
        self.taken_ids = set()

        if isinstance(parent, Gtk.Window):
            self.dialog.set_transient_for(parent)
            self.dialog.set_icon(parent.get_toplevel().get_icon())

        keep_one_line(self.ent_url_name)
        keep_one_line(self.ent_url)
        self.ent_url_name.connect('changed', self._on_field_changed)
        self.ent_url.connect('changed', self._on_field_changed)

    def _get_widgets(self):
        widget_names = (
            'btn_url_cancel',
            'btn_url_ok',
            'cbtn_url_quote',
            'ent_url_name',
            'ent_url',
            'lbl_url_name_error',
            'lbl_url_error',
        )

        for name in widget_names:
            setattr(self, name, self.gui.get_object(name))

        self.dialog = self.gui.get_object('WebLookupAdd')

    # METHODS #
    def run(self, taken_ids=()):
        """@param taken_ids: Ids already in use - a name deriving one of
        these (or a reserved built-in one) can't be added."""
        self.taken_ids = set(taken_ids)
        self.ent_url.set_text('')
        self.ent_url_name.set_text('')
        self.cbtn_url_quote.set_active(False)
        self.ent_url_name.grab_focus()
        self._update_ok_sensitivity()

        response = run_dialog(self.dialog)
        self.dialog.hide()

        if response != Gtk.ResponseType.OK:
            return None

        name = entry_value(self.ent_url_name)
        self.url = {
            'id': _slugify(name),
            'display_name': name,
            'url': entry_value(self.ent_url),
            'quoted': self.cbtn_url_quote.get_active(),
            'enabled': True,
        }
        return self.url

    # EVENT HANDLERS #
    def _on_field_changed(self, entry):
        self._update_ok_sensitivity()

    def _update_ok_sensitivity(self):
        error = self._name_error(_slugify(entry_value(self.ent_url_name)))
        self.lbl_url_name_error.set_text(error)
        self.lbl_url_name_error.set_visible(bool(error))
        url_ok, note = self._check_url(entry_value(self.ent_url))
        self.lbl_url_error.set_text(note)
        self.lbl_url_error.set_visible(bool(note))
        self.btn_url_ok.set_sensitive(bool(entry_value(self.ent_url_name)) and url_ok and not error)

    @staticmethod
    def _check_url(url):
        """Whether the URL can be added, and what to tell the user about it."""
        if not url:
            return False, ''
        schemes = ('http://', 'https://')
        if not url.lower().startswith(schemes):
            # Nothing to say yet while the scheme is being typed.
            if any(scheme.startswith(url.lower()) for scheme in schemes):
                return False, ''
            return False, _('The URL must start with http:// or https://.')
        try:
            parts = parse.urlsplit(url)
            # .port raises ValueError for a port that isn't a number up to 65535.
            host = parts.hostname if parts.port is None or parts.port >= 0 else None
        except ValueError:
            host = None
        if not host:
            # Nor while the host is.
            return False, ''
        if '%' in _VALID_PERCENT_RE.sub('', url):
            return False, _(
                # l10n: Keep %(percent)s, %(escaped)s and %(query)s as they are.
                'Write a literal %(percent)s as %(escaped)s, and use %(query)s for the selected text.'
            ) % {'percent': '%', 'escaped': '%25', 'query': '%(query)s'}
        if 'query' not in {m.group(1) for m in _PLACEHOLDER_RE.finditer(url)}:
            # l10n: Keep %(query)s as it is: the URL's place for the selected text.
            return True, _('Without %(query)s the look-up always opens the same page.') % {
                'query': '%(query)s'
            }
        return True, ''

    def _name_error(self, url_id):
        if url_id.startswith(BUILTIN_PREFIX):
            # l10n: "virtaal-" is a literal prefix - leave it untranslated
            return _('Names starting with "virtaal-" are reserved.')
        if url_id in self.taken_ids:
            return _('A web look-up with this name already exists.')
        return ''
