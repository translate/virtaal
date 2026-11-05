#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import gzip
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from cheroot import wsgi
from translate.storage import tmx

from virtaal.support import tmserver
from virtaal.support.tmauth import TOKEN_ENV, TOKEN_HEADER

_servers = []
TOKEN = 'the-token'


@pytest.fixture(autouse=True)
def _stop_servers():
    yield
    while _servers:
        _servers.pop().stop()


def _start_server(db_path):
    """Start a TM server on a free port; returns (app, port)."""
    # The same cheroot server main() builds, but one the test can stop.
    app = tmserver.TMServer(str(db_path), None, token=TOKEN, allowed_hosts=set())
    server = wsgi.Server(('127.0.0.1', 0), app.rest)
    # stop() waits for the serve loop's next wake-up, every 0.5s by default.
    server.expiration_interval = 0.01
    server.prepare()  # binds, so the port the OS picked is known
    port = server.bind_addr[1]
    threading.Thread(target=server.serve, daemon=True).start()
    _servers.append(server)
    _wait_for_port(port)
    return app, port


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _wait_for_port(port, timeout=10):
    """Wait until the server on C{port} accepts connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.05)
    pytest.fail('nothing accepted connections on port %d within %ds' % (port, timeout))


def _request(port, method, path, data=None, headers=None, token=TOKEN):
    url = 'http://127.0.0.1:%d%s' % (port, path)
    body = data.encode('utf-8') if isinstance(data, str) else data
    headers = dict(headers or {})
    if token is not None:
        headers[TOKEN_HEADER] = token
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read().decode('utf-8')


def _status(port, method, path, data=None, **kwargs):
    """The HTTP status of a request that may fail."""
    try:
        return _request(port, method, path, data, **kwargs)[0]
    except urllib.error.HTTPError as e:
        return e.code
    except (ConnectionResetError, ConnectionAbortedError):
        # Windows: the server answered before reading the body.
        if data is None:
            raise
        return 403


def _translate(port, source, slang, tlang):
    path = '/%s/%s/unit/%s' % (slang, tlang, quote(source, safe=''))
    return json.loads(_request(port, 'GET', path)[1])


def test_translate_unit_matches_a_non_ascii_source_exactly(tmp_path):
    # Real bug (#1405): PATH_INFO is PEP 3333 "native string" - UTF-8
    # bytes decoded as latin-1 - and selector.py used to match/route on
    # it directly without the required re-encode/re-decode round trip,
    # mangling any non-ASCII source string before it ever reached the
    # TM lookup. A Russian source used to score well under 100% against
    # its own exact match; confirmed 83% in the original report.
    app, port = _start_server(tmp_path / 'tm.db')
    source = 'Здравствуйте'
    app.tmdb.add_dict({'source': source, 'target': 'Hello', 'context': ''}, 'ru', 'en')

    matches = _translate(port, source, 'ru', 'en')

    assert matches, 'expected at least one match for an exact source string'
    assert matches[0]['source'] == source
    assert matches[0]['quality'] == 100.0


def test_translate_unit_still_matches_an_ascii_source(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    source = 'Hello world'
    app.tmdb.add_dict({'source': source, 'target': 'Bonjour le monde', 'context': ''}, 'en', 'fr')

    matches = _translate(port, source, 'en', 'fr')

    assert matches
    assert matches[0]['source'] == source
    assert matches[0]['quality'] == 100.0


def test_translate_unit_matches_a_source_containing_a_newline(tmp_path):
    # #4333: a multi-line source used to get HTTP 404 and no suggestions.
    app, port = _start_server(tmp_path / 'tm.db')
    source = 'Open the file\nnow please'
    app.tmdb.add_dict(
        {'source': source, 'target': 'Maak die lêer\nnou oop', 'context': ''}, 'en', 'af'
    )

    matches = _translate(port, source, 'en', 'af')

    assert matches[0]['source'] == source
    assert matches[0]['quality'] == 100.0


def test_translate_unit_matches_a_source_containing_a_slash(tmp_path):
    # #4373: cheroot leaves %2F encoded in PATH_INFO, so "Open/Save" was
    # looked up as "Open%2FSave".
    app, port = _start_server(tmp_path / 'tm.db')
    source = 'Open/Save'
    app.tmdb.add_dict({'source': source, 'target': 'Maak oop/Stoor', 'context': ''}, 'en', 'af')

    matches = _translate(port, source, 'en', 'af')

    assert matches[0]['source'] == source
    assert matches[0]['quality'] == 100.0


def test_translate_unit_matches_a_source_containing_a_percent_escape(tmp_path):
    # Decoded once: a literal "%2F" in the source stays "%2F".
    app, port = _start_server(tmp_path / 'tm.db')
    source = 'Size in KB%2Fs and 50% off'
    app.tmdb.add_dict({'source': source, 'target': 'x', 'context': ''}, 'en', 'af')

    matches = _translate(port, source, 'en', 'af')

    assert matches[0]['source'] == source
    assert matches[0]['quality'] == 100.0


def _decoded_path(monkeypatch, environ):
    monkeypatch.setattr(tmserver, 'request', SimpleNamespace(environ=environ))
    tmserver._decode_path_from_request_uri()
    return environ['PATH_INFO']


def test_decode_path_drops_the_query_string_and_the_script_name(monkeypatch):
    environ = {
        'REQUEST_URI': '/tm/en/af/unit/Open%2FSave?callback=x',
        'SCRIPT_NAME': '/tm',
        'PATH_INFO': '/en/af/unit/Open%2FSave',
    }

    assert _decoded_path(monkeypatch, environ) == '/en/af/unit/Open/Save'


def test_decode_path_keeps_path_info_without_a_request_uri(monkeypatch):
    environ = {'PATH_INFO': '/en/af/unit/Open%2FSave'}

    assert _decoded_path(monkeypatch, environ) == '/en/af/unit/Open%2FSave'


@pytest.mark.parametrize(
    'source',
    [
        'Press AND hold the power button',
        'Do NOT remove the cover while printing',
        'Place the printer NEAR the wall outlet',
    ],
)
def test_translate_unit_matches_a_source_with_a_capitalised_fts_operator(tmp_path, source):
    # #4332: an unquoted AND, NOT or NEAR made the full-text query fail.
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': source.lower(), 'target': 'x', 'context': ''}, 'en', 'af')

    matches = _translate(port, source, 'en', 'af')

    assert matches[0]['source'] == source.lower()


def test_add_unit_then_translate_unit_round_trips_over_http(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')

    status, body = _request(
        port, 'PUT', '/en/fr/unit/cat', json.dumps({'source': 'cat', 'target': 'chat'})
    )

    assert status == 200
    assert body == ''
    matches = _translate(port, 'cat', 'en', 'fr')
    assert matches[0]['target'] == 'chat'


def test_a_match_differing_in_placeables_comes_with_its_raw_quality(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    unit = {'source': 'Delete {0} files', 'target': 'Verwyder {0} lêers'}
    _request(port, 'PUT', '/en/af/unit/x', json.dumps(unit))

    (match,) = _translate(port, 'Delete %(count)s files', 'en', 'af')

    assert (match['target'], match['quality'], match['raw_quality']) == (unit['target'], 99, 59)


@pytest.mark.parametrize(('argv', 'abstract'), [((), True), (('--raw-quality',), False)])
def test_raw_quality_keeps_to_the_raw_text(monkeypatch, tmp_path, argv, abstract):
    made = []
    monkeypatch.setattr(tmserver.tmdb, 'TMDB', lambda *args: made.append(args) or _NoBackfill())

    _run_main(monkeypatch, tmp_path, *argv)

    assert made[0][-1] is abstract


class _NoBackfill:
    def start_backfill(self):
        pass


def test_the_server_fills_missing_abstracts_meanwhile(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(tmserver.tmdb.TMDB, 'start_backfill', lambda self: started.append(self))

    app = tmserver.TMServer(str(tmp_path / 'tm.db'), None)

    assert started == [app.tmdb]


def test_update_unit_changes_the_target(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    _request(port, 'PUT', '/en/fr/unit/dog', json.dumps({'source': 'dog', 'target': 'wrong'}))

    status, body = _request(
        port, 'POST', '/en/fr/unit/dog', json.dumps({'source': 'dog', 'target': 'chien'})
    )

    assert status == 200
    assert body == ''
    matches = _translate(port, 'dog', 'en', 'fr')
    assert any(m['target'] == 'chien' for m in matches)


def test_translate_unit_ignores_a_callback_parameter(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': 'bird', 'target': 'oiseau', 'context': ''}, 'en', 'fr')

    status, body = _request(port, 'GET', '/en/fr/unit/bird?callback=myCallback')

    assert status == 200
    assert json.loads(body)[0]['target'] == 'oiseau'


ROUTES = [
    ('GET', '/en/fr/unit/cat', None),
    ('PUT', '/en/fr/unit/cat', json.dumps({'source': 'cat', 'target': 'chat'})),
    ('POST', '/en/fr/unit/cat', json.dumps({'source': 'cat', 'target': 'chat'})),
    ('DELETE', '/en/fr/unit/cat', None),
    ('GET', '/en/fr/store/import', None),
    ('PUT', '/en/fr/store/import.po', 'msgid "cat"\nmsgstr "chat"\n'),
    (
        'POST',
        '/en/fr/store/import',
        json.dumps([{'source': 'cat', 'target': 'chat', 'context': ''}]),
    ),
    ('DELETE', '/en/fr/store/import', None),
]


@pytest.mark.parametrize(('method', 'path', 'data'), ROUTES)
@pytest.mark.parametrize('token', [None, '', 'the-wrong-token', TOKEN + 'x', 'the-tokén'])
def test_every_route_refuses_a_request_without_the_token(tmp_path, method, path, data, token):
    app, port = _start_server(tmp_path / 'tm.db')

    assert _status(port, method, path, data, token=token) == 403
    assert app.tmdb.translate_unit('cat', 'en', 'fr') == []


@pytest.mark.parametrize(('method', 'path', 'data'), ROUTES)
def test_every_route_refuses_a_request_with_an_origin(tmp_path, method, path, data):
    app, port = _start_server(tmp_path / 'tm.db')

    assert (
        _status(port, method, path, data, headers={'Origin': 'http://127.0.0.1:%d' % port}) == 403
    )
    assert app.tmdb.translate_unit('cat', 'en', 'fr') == []


@pytest.mark.parametrize(
    'host',
    ['example.com', 'example.com:%d', 'localhost.example.com', '127.0.0.1.example.com', '[::1', ''],
)
def test_a_request_for_another_host_is_refused(tmp_path, host):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': 'cat', 'target': 'chat', 'context': ''}, 'en', 'fr')
    host = host % port if '%d' in host else host

    assert _status(port, 'GET', '/en/fr/unit/cat', headers={'Host': host}) == 403


@pytest.mark.parametrize(
    'host',
    ['localhost:%d', 'LOCALHOST:%d', '127.0.0.1:%d', '127.0.0.3:%d', '[::1]:%d', 'localhost'],
)
def test_a_request_for_a_loopback_host_is_answered(tmp_path, host):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': 'cat', 'target': 'chat', 'context': ''}, 'en', 'fr')
    host = host % port if '%d' in host else host

    status, body = _request(port, 'GET', '/en/fr/unit/cat', headers={'Host': host})

    assert status == 200
    assert json.loads(body)[0]['target'] == 'chat'


def test_without_a_token_or_hosts_any_request_without_an_origin_is_answered(tmp_path):
    app = tmserver.TMServer(str(tmp_path / 'tm.db'), None)
    server = wsgi.Server(('127.0.0.1', 0), app.rest)
    server.expiration_interval = 0.01
    server.prepare()
    port = server.bind_addr[1]
    threading.Thread(target=server.serve, daemon=True).start()
    _servers.append(server)

    assert (
        _status(port, 'GET', '/en/fr/unit/cat', token=None, headers={'Host': 'example.com'}) == 200
    )
    assert (
        _status(
            port, 'GET', '/en/fr/unit/cat', token=None, headers={'Origin': 'http://example.com'}
        )
        == 403
    )


def test_virtaals_client_adds_a_store_and_looks_up_a_unit(tmp_path, monkeypatch):
    # The two requests Virtaal's local TM makes: add_store() on saving a
    # file, translate_unit() for suggestions.
    from virtaal.support.tmclient import TMClient

    _, port = _start_server(tmp_path / 'tm.db')
    client = TMClient('http://localhost:%d' % port, TOKEN)
    requests = []
    monkeypatch.setattr(client, 'add', lambda request: requests.append(request) or True)
    found = []

    def perform():
        request = requests.pop()
        request.curl.perform()
        request.handle_result()
        assert request.status == 200

    client.add_store('a.po', [{'source': 'cat', 'target': 'chat', 'context': ''}], 'en', 'fr')
    perform()
    client.translate_unit(
        'cat', 'en', 'fr', callback=lambda widget, id, matches: found.append(matches)
    )
    perform()

    assert found[0][0]['target'] == 'chat'


def test_a_request_for_the_bind_name_is_answered(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.allowed_hosts = {'tm.localdomain'}

    assert (
        _status(port, 'GET', '/en/fr/unit/cat', headers={'Host': 'tm.localdomain:%d' % port}) == 200
    )


def _resolves_to(monkeypatch, *addresses):
    def getaddrinfo(host, port):
        if not addresses:
            raise OSError('unknown host')
        return [(None, None, None, '', (address, 0)) for address in addresses]

    monkeypatch.setattr(tmserver.socket, 'getaddrinfo', getaddrinfo)


@pytest.mark.parametrize('bind', ['localhost', 'LocalHost', '127.0.0.1', '127.0.0.2', '::1'])
def test_binds_loopback_for_a_loopback_address(monkeypatch, bind):
    _resolves_to(monkeypatch)

    assert tmserver.binds_loopback(bind)


@pytest.mark.parametrize(
    ('addresses', 'expected'),
    [
        (('127.0.0.1', '::1'), True),
        (('fe80::1%lo0', '::1'), False),
        (('127.0.0.1', '192.168.1.1'), False),
        ((), False),
    ],
)
def test_binds_loopback_resolves_a_name(monkeypatch, addresses, expected):
    _resolves_to(monkeypatch, *addresses)

    assert tmserver.binds_loopback('tm.localdomain') is expected


@pytest.mark.parametrize('bind', ['0.0.0.0', '::', '192.168.1.1'])
def test_binds_loopback_is_false_elsewhere(bind):
    assert not tmserver.binds_loopback(bind)


def _json(port, method, path, data=None):
    """(status, decoded reply) of a request, error replies too."""
    if data is not None and not isinstance(data, (str, bytes)):
        data = json.dumps(data)
    try:
        status, body = _request(port, method, path, data)
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read().decode('utf-8')
    return status, json.loads(body)


def _store_path(path, slang='en', tlang='fr'):
    return '/%s/%s/store/%s' % (slang, tlang, quote(path, safe=''))


PO = '/home/user/fr.po'


def test_forget_unit_removes_the_target(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': 'cat', 'target': 'chat', 'context': ''}, 'en', 'fr')
    app.tmdb.add_dict({'source': 'cat', 'target': 'minou', 'context': ''}, 'en', 'fr')

    status, reply = _json(port, 'DELETE', '/en/fr/unit/cat', {'target': 'chat'})

    assert (status, reply) == (200, {'removed': 1})
    assert [m['target'] for m in _translate(port, 'cat', 'en', 'fr')] == ['minou']


@pytest.mark.parametrize('body', [None, 'not JSON', {'context': ''}])
def test_forget_unit_needs_a_target(tmp_path, body):
    _, port = _start_server(tmp_path / 'tm.db')

    status, _reply = _json(port, 'DELETE', '/en/fr/unit/cat', body)

    assert status == 400


def test_add_store_then_translate_unit_finds_the_loaded_units(tmp_path):
    # The older server's bare list: added, replacing nothing.
    app, port = _start_server(tmp_path / 'tm.db')
    units = json.dumps([{'source': 'fish', 'target': 'poisson', 'context': ''}])

    status, body = _request(port, 'POST', '/en/fr/store/myimport', units)

    assert status == 200
    assert body == 'added 1 units from myimport'
    matches = _translate(port, 'fish', 'en', 'fr')
    assert matches[0]['target'] == 'poisson'
    assert app.tmdb.store_stats('', 'en', 'fr')['units'] == 1


def test_posting_a_stores_units_syncs_it(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    units = [
        {'source': 'fish', 'target': 'poisson', 'context': '', 'key': 'fish'},
        {'source': 'cat', 'target': 'chat', 'context': '', 'key': 'cat'},
    ]
    _json(port, 'POST', _store_path(PO), {'units': units, 'replace': True})

    status, reply = _json(
        port,
        'POST',
        _store_path(PO),
        {'units': [{**units[0], 'target': 'un poisson'}], 'replace': True},
    )

    assert (status, reply) == (200, {'added': 0, 'replaced': 1, 'removed': 1})
    assert [m['target'] for m in _translate(port, 'fish', 'en', 'fr')] == ['un poisson']
    assert _translate(port, 'cat', 'en', 'fr') == []


def test_posting_a_bundle_members_units(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    units = [{'source': 'fish', 'target': 'poisson', 'context': ''}]

    _json(port, 'POST', _store_path('/tmp/b.zip'), {'units': units, 'member': 'a.xlf'})

    status, reply = _json(port, 'GET', _store_path('/tmp/b.zip') + '?member=a.xlf')
    assert (status, reply['units']) == (200, 1)
    assert _json(port, 'GET', _store_path('/tmp/b.zip'))[0] == 404


@pytest.mark.parametrize(
    ('path', 'body'),
    [(PO, {'replace': True}), (PO, '"units"'), ('', {'units': []})],
    ids=['neither', 'not-a-dict', 'legacy-store'],
)
def test_posting_neither_units_nor_exclude_is_refused(tmp_path, path, body):
    _, port = _start_server(tmp_path / 'tm.db')

    assert _json(port, 'POST', _store_path(path), body)[0] == 400


def test_excluding_a_store_over_http(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    units = [{'source': 'fish', 'target': 'poisson', 'context': ''}]
    _json(port, 'POST', _store_path(PO), {'units': units})

    status, reply = _json(port, 'POST', _store_path(PO), {'exclude': True})

    assert (status, reply) == (200, {'exclude': True})
    assert _translate(port, 'fish', 'en', 'fr') == []
    assert _json(port, 'POST', _store_path(PO), {'units': units}) == (200, {'excluded': True})
    assert _json(port, 'GET', _store_path(PO))[1]['exclude'] is True


def test_upload_store_imports_an_uploaded_file(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    po_content = 'msgid "tree"\nmsgstr "arbre"\n'

    status, reply = _json(port, 'PUT', _store_path('/home/user/import.po'), po_content)

    assert (status, reply) == (200, {'added': 1, 'replaced': 0, 'removed': 0})
    matches = _translate(port, 'tree', 'en', 'fr')
    assert matches[0]['target'] == 'arbre'
    stats = app.tmdb.store_stats('/home/user/import.po', 'en', 'fr')
    assert stats['kind'] == tmserver.tmdb.STORE_IMPORTED


def test_get_store_stats(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    units = [{'source': 'fish', 'target': 'poisson', 'context': ''}]
    _json(port, 'POST', _store_path(PO), {'units': units})

    status, reply = _json(port, 'GET', _store_path(PO))

    assert status == 200
    assert reply['units'] == 1
    assert reply['kind'] == tmserver.tmdb.STORE_SAVED
    assert reply['exclude'] is False
    assert isinstance(reply['updated'], int)


def test_get_store_stats_of_an_unknown_store(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')

    assert _json(port, 'GET', _store_path('myimport'))[0] == 404


def test_store_routes_accept_a_name_containing_a_newline(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    units = [{'source': 'fish', 'target': 'poisson', 'context': ''}]
    _json(port, 'POST', _store_path('my\nimport'), {'units': units})

    status, reply = _json(port, 'GET', _store_path('my\nimport'))

    assert (status, reply['units']) == (200, 1)


def test_forget_store(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')
    units = [{'source': 'fish', 'target': 'poisson', 'context': ''}]
    _json(port, 'POST', _store_path(PO), {'units': units})

    assert _json(port, 'DELETE', _store_path(PO)) == (200, {'removed': 1})

    assert _translate(port, 'fish', 'en', 'fr') == []
    assert _json(port, 'DELETE', _store_path(PO))[0] == 404


def test_forget_the_legacy_store(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.add_dict({'source': 'cat', 'target': 'chat', 'context': ''}, 'en', 'fr')

    assert _json(port, 'DELETE', '/en/fr/store/') == (200, {'removed': 1})

    assert _translate(port, 'cat', 'en', 'fr') == []


def test_list_stores(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.sync_store(PO, [{'source': 'fish', 'target': 'poisson'}], 'en', 'fr')

    status, reply = _json(port, 'GET', '/stores')

    assert status == 200
    assert [(s['path'], s['exists']) for s in reply] == [(PO, False)]
    assert [(p['source_lang'], p['target_lang'], p['units']) for p in reply[0]['pairs']] == [
        ('en', 'fr', 1)
    ]


def test_export(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    app.tmdb.sync_store(PO, [{'source': 'fish', 'target': 'poisson'}], 'en', 'fr')
    app.tmdb.sync_store('/other.po', [{'source': 'cat', 'target': 'chat'}], 'en', 'fr')

    url = 'http://127.0.0.1:%d/en/fr/export?store=%s' % (port, quote(PO, safe=''))
    req = urllib.request.Request(url, headers={TOKEN_HEADER: TOKEN})
    with urllib.request.urlopen(req, timeout=5) as resp:
        content_type = resp.headers['Content-Type']
        exported = tmx.tmxfile(resp.read())

    assert content_type == 'application/x-tmx+xml'
    assert [u.target for u in exported.units] == ['poisson']
    _status, whole = _request(port, 'GET', '/en/fr/export')
    assert len(tmx.tmxfile(whole.encode('utf-8')).units) == 2
    assert _json(port, 'GET', '/en/fr/export?store=nowhere')[0] == 404


def test_unknown_path_returns_404(tmp_path):
    _, port = _start_server(tmp_path / 'tm.db')

    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _request(port, 'GET', '/nonexistent')

    assert excinfo.value.code == 404


# __init__()'s bytes-tmdbfile decode and tmfiles-loading branches #


def test_init_decodes_a_bytes_tmdbfile(tmp_path):
    db_path = str(tmp_path / 'tm.db').encode(sys.getfilesystemencoding())

    server = tmserver.TMServer(db_path, None)

    assert (
        server.tmdb.add_dict({'source': 'cat', 'target': 'chat', 'context': ''}, 'en', 'fr') is None
    )
    assert server.tmdb.translate_unit('cat', 'en', 'fr')


def test_init_loads_a_single_tm_file(tmp_path):
    po_path = tmp_path / 'seed.po'
    po_path.write_text('msgid "cat"\nmsgstr "chat"\n')

    server = tmserver.TMServer(
        str(tmp_path / 'tm.db'), str(po_path), source_lang='en', target_lang='fr'
    )

    matches = server.tmdb.translate_unit('cat', 'en', 'fr')
    assert matches[0]['target'] == 'chat'


def test_init_loads_a_list_of_tm_files(tmp_path):
    po1 = tmp_path / 'a.po'
    po1.write_text('msgid "cat"\nmsgstr "chat"\n')
    po2 = tmp_path / 'b.po'
    po2.write_text('msgid "dog"\nmsgstr "chien"\n')

    server = tmserver.TMServer(
        str(tmp_path / 'tm.db'), [str(po1), str(po2)], source_lang='en', target_lang='fr'
    )

    assert server.tmdb.translate_unit('cat', 'en', 'fr')[0]['target'] == 'chat'
    assert server.tmdb.translate_unit('dog', 'en', 'fr')[0]['target'] == 'chien'


# build_parser() #


def test_build_parser_defaults():
    args = tmserver.build_parser().parse_args([])

    assert args.tmdbfile == ':memory:'
    assert args.tmfiles is None
    assert args.bind == 'localhost'
    assert args.port == 8888
    assert args.max_candidates == 3
    assert args.min_similarity == 75
    assert args.max_length == 1000
    assert args.abstract is True
    assert args.debug is False


def test_build_parser_parses_provided_options():
    args = tmserver.build_parser().parse_args(
        [
            '-d',
            'my.db',
            '-f',
            'a.po',
            '-f',
            'b.po',
            '-s',
            'en',
            '-t',
            'fr',
            '-b',
            '0.0.0.0',
            '-p',
            '9999',
            '--max-candidates',
            '5',
            '--min-similarity',
            '50',
            '--max-length',
            '500',
            '--debug',
        ]
    )

    assert args.tmdbfile == 'my.db'
    assert args.tmfiles == ['a.po', 'b.po']
    assert args.source_lang == 'en'
    assert args.target_lang == 'fr'
    assert args.bind == '0.0.0.0'
    assert args.port == 9999
    assert args.max_candidates == 5
    assert args.min_similarity == 50
    assert args.max_length == 500
    assert args.debug is True


# main() - in-process, with the actual server bind/listen stubbed out #


class _FakeServer:
    def __init__(self, bind_addr, serve=None):
        self.bind_addr = bind_addr
        self.socket = SimpleNamespace(getsockname=lambda: bind_addr)
        self.wsgi_app = None
        self.served = []
        self.stopped = False
        self._serve = serve

    def serve(self):
        self.served.append(self.wsgi_app)
        if self._serve:
            self._serve()

    def stop(self):
        self.stopped = True


def _run_main(monkeypatch, tmp_path, *argv, serve=None):
    """main() for C{argv}; returns the server it listened with and the
    (bind, port) it asked listen() for."""
    asked = []
    server = _FakeServer(('127.0.0.1', 4321), serve)
    monkeypatch.setattr(tmserver, 'listen', lambda bind, port: asked.append((bind, port)) or server)
    monkeypatch.setattr(sys, 'argv', ['tmserver', '-d', str(tmp_path / 'tm.db'), *argv])
    tmserver.main()
    return server, asked


def test_main_listens_on_the_parsed_bind_and_port_and_serves_the_app(monkeypatch, tmp_path):
    server, asked = _run_main(monkeypatch, tmp_path, '-b', '127.0.0.1', '-p', '1234')

    assert asked == [('127.0.0.1', 1234)]
    assert len(server.served) == 1 and isinstance(server.served[0], tmserver.Bottle)
    assert server.stopped


def test_main_prints_the_url_it_listens_on(monkeypatch, tmp_path, capsys):
    _run_main(monkeypatch, tmp_path)

    assert capsys.readouterr().out == 'http://127.0.0.1:4321/tmserver\n'


def test_main_exits_without_a_traceback_when_it_cant_listen(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(tmserver, 'listen', lambda bind, port: None)
    monkeypatch.setattr(sys, 'argv', ['tmserver', '-d', str(tmp_path / 'tm.db')])

    with pytest.raises(SystemExit) as exc:
        tmserver.main()

    assert exc.value.code == 1
    assert capsys.readouterr().out == ''


def test_main_stops_the_server_when_the_database_cant_be_opened(monkeypatch, tmp_path, capsys):
    # Its worker threads would otherwise keep the process alive.
    server = _FakeServer(('127.0.0.1', 4321))
    monkeypatch.setattr(tmserver, 'listen', lambda bind, port: server)
    monkeypatch.setattr(sys, 'argv', ['tmserver', '-d', str(tmp_path / 'tm.db')])

    def broken(*args, **kwargs):
        raise RuntimeError('damaged')

    monkeypatch.setattr(tmserver, 'TMServer', broken)

    with pytest.raises(RuntimeError):
        tmserver.main()

    assert server.stopped and server.served == []
    # No URL: Virtaal leaves Local TM off.
    assert capsys.readouterr().out == ''


def test_main_uses_a_more_verbose_format_when_debugging(monkeypatch, tmp_path):
    basic_config_calls = []
    monkeypatch.setattr(
        tmserver.logging, 'basicConfig', lambda **kwargs: basic_config_calls.append(kwargs)
    )

    _run_main(monkeypatch, tmp_path, '--debug')

    assert basic_config_calls[0]['level'] == tmserver.logging.DEBUG
    assert '%(funcName)s' in basic_config_calls[0]['format']


def test_main_swallows_a_keyboard_interrupt_from_the_server(monkeypatch, tmp_path):
    def interrupt():
        raise KeyboardInterrupt

    server, _asked = _run_main(monkeypatch, tmp_path, serve=interrupt)  # must not raise

    assert server.stopped


def _main_server(monkeypatch, tmp_path, *argv):
    """The TMServer main() builds for C{argv}, without serving."""
    built = []
    real = tmserver.TMServer
    monkeypatch.setattr(
        tmserver,
        'TMServer',
        lambda *args, **kwargs: built.append(real(*args, **kwargs)) or built[-1],
    )
    _run_main(monkeypatch, tmp_path, *argv)
    return built[0]


def test_main_takes_the_token_from_the_environment(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(TOKEN_ENV, 'from-virtaal')

    server = _main_server(monkeypatch, tmp_path)

    assert server.token == 'from-virtaal'
    assert 'from-virtaal' not in capsys.readouterr().err


def test_main_makes_and_prints_a_token_without_one(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    server = _main_server(monkeypatch, tmp_path)

    assert len(server.token) >= 32
    assert capsys.readouterr().err == '%s: %s\n' % (TOKEN_HEADER, server.token)
    assert _main_server(monkeypatch, tmp_path).token != server.token


@pytest.mark.parametrize('bind', ['localhost', '127.0.0.1', '127.0.0.2', '::1'])
def test_main_answers_only_loopback_names_when_bound_to_loopback(monkeypatch, tmp_path, bind):
    monkeypatch.setenv(TOKEN_ENV, TOKEN)

    server = _main_server(monkeypatch, tmp_path, '-b', bind)

    assert server.allowed_hosts == {bind}


@pytest.mark.parametrize('bind', ['0.0.0.0', '192.168.1.1', 'tm.example.org'])
def test_main_answers_any_host_name_when_bound_elsewhere(monkeypatch, tmp_path, bind):
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    _resolves_to(monkeypatch, '192.0.2.1')

    server = _main_server(monkeypatch, tmp_path, '-b', bind)

    assert server.allowed_hosts is None


def test_main_serves_over_http_as_the_subprocess_localtm_spawns(tmp_path):
    # localtm.py always launches tmserver this way ("-m
    # virtaal.support.tmserver"), never by importing TMServer directly -
    # this is the one test that actually goes through main()'s argument
    # parsing and server, not just the class.
    port = _free_port()
    command = [
        sys.executable,
        '-m',
        'virtaal.support.tmserver',
        '-b',
        '127.0.0.1',
        '-p',
        str(port),
        '-d',
        str(tmp_path / 'tm.db'),
    ]
    proc = subprocess.Popen(command, env=dict(os.environ, **{TOKEN_ENV: TOKEN}))
    try:
        _wait_for_port(port)
        assert _status(port, 'GET', '/tmserver/en/fr/unit/owl', token=None) == 403
        _request(
            port,
            'PUT',
            '/tmserver/en/fr/unit/owl',
            json.dumps({'source': 'owl', 'target': 'hibou'}),
        )

        status, body = _request(port, 'GET', '/tmserver/en/fr/unit/owl')

        assert status == 200
        assert json.loads(body)[0]['target'] == 'hibou'
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)


def test_upload_store_rejects_a_file_it_cant_read(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')

    status, reply = _json(port, 'PUT', _store_path('/home/user/memory.tmx'), 'not XML')

    assert (status, reply) == (400, {'error': 'unreadable file'})
    assert app.tmdb.list_stores() == []


TRADOS = os.path.join('devsupport', 'testfiles', 'trados')


def test_upload_store_imports_a_trados_studio_tm_in_its_own_languages(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    sample = os.path.join(TRADOS, 'rws-trados-studio-api-samples', 'Software En-De.sdltm.gz')
    with gzip.open(sample) as f:
        data = f.read()

    status, reply = _json(port, 'PUT', _store_path('/home/user/Software En-De.sdltm'), data)

    assert (status, reply) == (200, {'added': 12, 'replaced': 0, 'removed': 0})
    matches = _translate(port, 'Configuring the Spelling Checker', 'en', 'de')
    assert matches[0]['target'] == 'Die Rechtschreibprüfung konfigurieren:'
    assert _translate(port, 'Configuring the Spelling Checker', 'en', 'fr') == []


def test_upload_store_imports_each_translated_trados_segment(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    with open(os.path.join(TRADOS, 'okapi', 'test-weird-ids.docx.sdlxliff'), 'rb') as f:
        data = f.read()

    status, reply = _json(port, 'PUT', _store_path('/home/user/a.docx.sdlxliff'), data)

    # Segment "1 a" is a draft; 2 and 3 are untranslated.
    assert (status, reply) == (200, {'added': 1, 'replaced': 0, 'removed': 0})
    assert _translate(port, 'and more text goes here.', 'en', 'fr')[0]['target'] == (
        'Plus de texte ici.'
    )


def test_the_tm_server_process_reads_trados_segments():
    # The local TM server runs in its own process.
    code = (
        'import sys, virtaal.support.tmserver;'
        ' print("virtaal.support.sdlxliff_compat" in sys.modules)'
    )
    result = subprocess.run(
        [sys.executable, '-c', code], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == 'True'


def test_upload_store_imports_a_termbase_in_the_asked_for_pair(tmp_path):
    app, port = _start_server(tmp_path / 'tm.db')
    with open(os.path.join(TRADOS, 'kaur2k-termconv', 'mili_1.xml'), 'rb') as f:
        data = f.read()

    status, reply = _json(port, 'PUT', _store_path('/home/user/mili_1.xml', 'en', 'et'), data)

    assert status == 200
    assert _translate(port, 'abort', 'en', 'et')[0]['target'] == 'katkestus'


# listen() and server_url() #


def _listen(bind, port):
    server = tmserver.listen(bind, port)
    if server is not None:
        _servers.append(server)
    return server


def test_listen_takes_the_port_asked_for_when_free():
    port = _free_port()

    assert _listen('127.0.0.1', port).bind_addr == ('127.0.0.1', port)


def test_listen_takes_a_free_port_when_the_one_asked_for_is_taken(caplog):
    caplog.set_level('INFO', logger=tmserver.__name__)
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', 0))
        taken.listen()
        port = taken.getsockname()[1]

        host, other = _listen('127.0.0.1', port).bind_addr

    assert host == '127.0.0.1'
    assert other not in (port, 0)
    assert "Can't listen on 127.0.0.1 port %d" % port in caplog.text
    # Another Virtaal's server is the usual reason: no warning.
    assert [r.levelname for r in caplog.records] == ['INFO']


def test_listen_is_none_when_it_cant_listen_at_all(caplog):
    # 192.0.2.1 (TEST-NET-1) is no address of this host.
    assert _listen('192.0.2.1', _free_port()) is None
    assert "Can't listen on 192.0.2.1 port 0" in caplog.text


@pytest.mark.parametrize('bind', ['', 'h\x00st', 'h\u00f4st.\u202e'])
def test_listen_is_none_for_a_bind_that_cant_be_used(bind):
    assert _listen(bind, _free_port()) is None


@pytest.mark.parametrize('port', [-1, 70000])
def test_listen_takes_a_free_port_for_a_port_out_of_range(port):
    host, other = _listen('127.0.0.1', port).bind_addr

    assert 0 < other < 65536


@pytest.mark.parametrize(
    ('sockname', 'url'),
    [
        (('127.0.0.1', 5), 'http://127.0.0.1:5/tm'),
        (('::1', 5, 0, 0), 'http://[::1]:5/tm'),
        (('0.0.0.0', 5), 'http://127.0.0.1:5/tm'),
        (('::', 5, 0, 0), 'http://[::1]:5/tm'),
        (('192.168.1.1', 5), 'http://192.168.1.1:5/tm'),
        (('fe80::1%lo0', 5, 0, 1), 'http://[fe80::1%25lo0]:5/tm'),
        (('fe80::1', 5, 0, 1), 'http://[fe80::1%251]:5/tm'),
    ],
)
def test_server_url(sockname, url):
    assert tmserver.server_url(sockname, '/tm') == url


def _launch(tmp_path, name, *argv):
    """A tmserver subprocess, as localtm.py starts one."""
    command = [sys.executable, '-m', 'virtaal.support.tmserver', '-d', str(tmp_path / name), *argv]
    return subprocess.Popen(
        command,
        env=dict(os.environ, **{TOKEN_ENV: name}),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _reported_url(proc, timeout=10):
    """The first line C{proc} prints; None if it prints none in time."""
    lines = []
    reader = threading.Thread(target=lambda: lines.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    return lines[0].decode('ascii').strip() or None if lines else None


def _get(url, token):
    req = urllib.request.Request(url + '/en/fr/unit/owl', headers={TOKEN_HEADER: token})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        e.close()
        return e.code


def test_servers_started_together_on_one_port_each_report_their_own(tmp_path):
    # Several Virtaal windows opened at once all ask for the same port.
    port = _free_port()
    procs = [_launch(tmp_path, name, '-b', '127.0.0.1', '-p', str(port)) for name in ('a', 'b')]
    try:
        urls = [_reported_url(proc) for proc in procs]

        assert None not in urls
        assert len(set(urls)) == 2
        assert [_get(url, name) for url, name in zip(urls, 'ab')] == [200, 200]
        assert [_get(url, name) for url, name in zip(urls, 'ba')] == [403, 403]
    finally:
        errors = []
        for proc in procs:
            proc.kill()
            errors.append(proc.communicate()[1])
    assert not [e for e in errors if b'WARNING' in e]


def test_a_server_that_cant_listen_exits_without_a_traceback(tmp_path):
    # 192.0.2.1 (TEST-NET-1) is no address of this host.
    proc = _launch(tmp_path, 'a', '-b', '192.0.2.1', '-p', str(_free_port()))

    try:
        out, err = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()

    assert proc.returncode == 1
    assert out == b''
    assert b'Traceback' not in err
