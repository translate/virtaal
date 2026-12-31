#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import builtins
import logging
import os
import socket
import sys
from types import SimpleNamespace

import certifi
import pycurl
import pytest
from gi.repository import GLib

from virtaal.support import httpclient
from virtaal.support.httpclient import HTTPClient, HTTPRequest, RESTRequest

# HTTPRequest's own CA bundle configuration - pycurl's wheel bundles no
# CA bundle of its own, so without this, verification silently depends
# on whatever (if anything) the host's OpenSSL default search path
# finds. A plain dict-recording stand-in for pycurl.Curl(), since
# real Curl objects don't support reading back a setopt value.


class _RecordingCurl:
    def __init__(self):
        self.opts = {}

    def setopt(self, opt, value):
        self.opts[opt] = value

    def getinfo(self, opt):
        return None


def test_configures_the_ca_bundle_via_certifi(monkeypatch):
    monkeypatch.setattr('virtaal.support.httpclient.pycurl.Curl', _RecordingCurl)

    req = HTTPRequest('http://example.com')

    assert req.curl.opts[pycurl.CAINFO] == certifi.where()


# RESTRequest: URL-building around an optional id and query params.
# get_effective_url() reflects the built URL directly from the real
# curl handle, even before any transfer is ever performed.


def test_restrequest_leaves_the_url_unchanged_without_an_id_or_params():
    req = RESTRequest('http://example.com/unit', '')
    assert req.get_effective_url() == 'http://example.com/unit'


def test_restrequest_appends_the_id_url_encoded():
    req = RESTRequest('http://example.com/unit', 'hello world')
    assert req.get_effective_url() == 'http://example.com/unit/hello%20world'


def test_restrequest_sends_a_surrogate_as_a_replacement_character():
    # #5469: UTF-8 can't hold one; the request raised UnicodeEncodeError.
    req = RESTRequest('http://example.com/unit', 'a\ud800b', params={'q': 'c\udfffd', 'n': 1})
    assert req.get_effective_url() == 'http://example.com/unit/a%EF%BF%BDb?q=c%EF%BF%BDd&n=1'


def test_restrequest_appends_params_as_a_query_string():
    req = RESTRequest('http://example.com/unit', '', params={'a': '1'})
    assert req.get_effective_url() == 'http://example.com/unit?a=1'


def test_restrequest_appends_both_an_id_and_params():
    req = RESTRequest('http://example.com/unit', 'x', params={'a': '1'})
    assert req.get_effective_url() == 'http://example.com/unit/x?a=1'


# HTTPRequest.handle_result(): status-code -> signal dispatch.
# pycurl.Curl doesn't allow shadowing its own methods on an instance
# (only adding genuinely new attributes, as the real code itself does
# with `self.curl.request = self`), so swap the whole curl attribute
# for a stub instead.


def _signal_after_status(status):
    req = HTTPRequest('http://example.com')
    req.curl = SimpleNamespace(getinfo=lambda opt: status)
    fired = []
    for signal in ('http-success', 'http-redirect', 'http-client-error', 'http-server-error'):
        req.connect(signal, lambda r, arg, signal=signal: fired.append(signal))
    req.handle_result()
    return fired


def test_handle_result_emits_http_success_for_2xx():
    assert _signal_after_status(200) == ['http-success']


def test_handle_result_emits_http_redirect_for_3xx():
    assert _signal_after_status(301) == ['http-redirect']


def test_handle_result_emits_http_client_error_for_4xx():
    assert _signal_after_status(404) == ['http-client-error']


def test_handle_result_emits_http_server_error_for_5xx():
    assert _signal_after_status(500) == ['http-server-error']


def test_handle_result_reports_no_http_status_as_an_error():
    assert _signal_after_status(0) == ['http-server-error']


def test_handle_result_reports_an_informational_status_as_an_error():
    assert _signal_after_status(101) == ['http-server-error']


def test_handle_failure_reports_no_response_with_its_reason():
    req = HTTPRequest('http://example.com')
    fired = []
    for signal in (
        'http-success',
        'http-redirect',
        'http-client-error',
        'http-server-error',
        'http-failed',
    ):
        req.connect(signal, lambda r, arg, signal=signal: fired.append((signal, arg)))

    req.handle_failure('Could not resolve host')

    assert fired == [('http-failed', 'Could not resolve host')]
    assert req.status == 0


def test_get_effective_url_reads_it_from_curl():
    req = HTTPRequest('http://example.com')
    req.curl = SimpleNamespace(getinfo=lambda opt: 'http://example.com/redirected')

    assert req.get_effective_url() == 'http://example.com/redirected'


# HTTPClient.add()/run(): the request queue and its GLib idle-driven
# pump - real requests are pure-Python pycurl handles, so a fake
# CurlMulti isolates this state machine from any actual network I/O.


class _FakeCurlMulti:
    def __init__(self):
        self.added = []
        self.removed = []
        self.perform_result = (pycurl.E_MULTI_OK, 0)
        self.info_read_result = (0, [], [])

    def add_handle(self, handle):
        self.added.append(handle)

    def remove_handle(self, handle):
        self.removed.append(handle)

    def perform(self):
        return self.perform_result

    def info_read(self):
        return self.info_read_result


def _client():
    client = HTTPClient()
    client.curl = _FakeCurlMulti()
    return client


class _FakeRequest:
    # SimpleNamespace defines __eq__, which makes it unhashable - these
    # go into HTTPClient.requests, a real set.
    def __init__(self, curl=None, handle_result=None, url='http://example.com'):
        self.curl = curl
        self.url = url
        self.failures = 0
        if handle_result is not None:
            self.handle_result = handle_result

    def handle_failure(self, reason=None):
        self.failures += 1


def test_add_declines_once_the_queue_is_full(monkeypatch):
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    idle = []
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: idle.append((func, args)))
    client = _client()
    for n in range(client.MAX_ACTIVE + client.MAX_WAITING):
        assert client.add(_FakeRequest(curl=n)) is True
    request = _FakeRequest(curl='handle')

    assert client.add(request) is False

    assert request not in client.requests
    assert 'handle' not in client.curl.added
    # Reported from the main loop: get() connects the callbacks after add().
    assert request.failures == 0
    for func, args in idle:
        assert func(*args) is False
    assert request.failures == 1


def _sent(client, count):
    requests = [_FakeRequest(curl='handle %d' % n) for n in range(count)]
    for request in requests:
        assert client.add(request) is True
    return requests


def test_a_request_past_the_most_sent_at_once_waits_its_turn(monkeypatch):
    # #4866: it was dropped, and its caller waited for good.
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    client = _client()
    requests = _sent(client, client.MAX_ACTIVE + 2)
    first, waiting = requests[0], requests[-2:]
    assert client.curl.added == [r.curl for r in requests[:-2]]
    assert set(waiting) <= client.requests

    first.handle_result = lambda: None
    client.curl.info_read_result = (0, [SimpleNamespace(request=first)], [])
    client.curl.perform_result = (pycurl.E_MULTI_OK, 0)

    assert client.perform() is True
    assert client.curl.added[-1] == waiting[0].curl
    assert waiting[1].curl not in client.curl.added
    assert first not in client.requests


def test_a_waiting_request_is_sent_when_one_sent_fails(monkeypatch):
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    client = _client()
    requests = _sent(client, client.MAX_ACTIVE + 1)

    handle = SimpleNamespace(request=requests[0])
    client.curl.info_read_result = (0, [], [(handle, 7, 'refused')])
    client.perform()

    assert client.curl.added[-1] == requests[-1].curl


def test_a_request_made_in_a_reply_callback_counts_the_answered_one_gone(monkeypatch):
    # With the queue full, the answered one's slot is the follow-up's.
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    client = _client()
    requests = _sent(client, client.MAX_ACTIVE + client.MAX_WAITING)
    added = []
    requests[0].handle_result = lambda: added.append(client.add(_FakeRequest(curl='follow-up')))
    client.curl.info_read_result = (0, [SimpleNamespace(request=requests[0])], [])

    client.perform()

    assert added == [True]


def test_the_pump_stops_once_the_waiting_ones_are_answered(monkeypatch):
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    client = _client()
    requests = _sent(client, client.MAX_ACTIVE + 1)
    for request in requests:
        request.handle_result = lambda: None

    client.curl.info_read_result = (0, [SimpleNamespace(request=r) for r in requests[:-1]], [])
    assert client.perform() is True
    client.curl.info_read_result = (0, [SimpleNamespace(request=requests[-1])], [])
    assert client.perform() is False

    assert client.requests == set()
    assert client.running is False


def test_add_queues_the_request_and_starts_the_pump(monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        GLib, 'timeout_add', lambda interval, func: scheduled.append((interval, func))
    )
    client = _client()
    request = _FakeRequest(curl='handle')

    assert client.add(request) is True

    assert request in client.requests
    assert client.curl.added == ['handle']
    assert client.running is True
    assert scheduled == [(100, client.perform)]


def test_run_does_not_schedule_a_second_timeout_while_already_running(monkeypatch):
    scheduled = []
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: scheduled.append(func))
    client = _client()

    client.run()
    client.run()

    assert len(scheduled) == 1


# HTTPClient.perform(): drains completed/failed handles and reports
# whether GLib should keep calling it back.


def test_perform_stops_the_pump_once_all_handles_are_done():
    client = _client()
    client.running = True
    client.curl.perform_result = (pycurl.E_MULTI_OK, 0)

    assert client.perform() is False
    assert client.running is False


def test_perform_keeps_the_pump_running_while_handles_remain():
    client = _client()
    client.running = True
    client.curl.perform_result = (pycurl.E_CALL_MULTI_PERFORM, 2)

    assert client.perform() is True
    assert client.running is True


def test_perform_closes_a_completed_request():
    client = _client()
    client.running = True
    results = []
    request = _FakeRequest(handle_result=lambda: results.append('done'))
    handle = SimpleNamespace(request=request)
    client.requests = {request}
    client.curl.info_read_result = (0, [handle], [])

    client.perform()

    assert results == ['done']
    assert request not in client.requests
    assert handle in client.curl.removed


def test_perform_closes_a_failed_request_without_calling_handle_result():
    client = _client()
    client.running = True
    request = _FakeRequest(
        handle_result=lambda: (_ for _ in ()).throw(
            AssertionError('a failed request should not be treated as completed')
        )
    )
    handle = SimpleNamespace(request=request)
    client.requests = {request}
    client.curl.info_read_result = (0, [], [(handle, 42, 'timed out')])

    client.perform()

    assert request not in client.requests
    assert handle in client.curl.removed
    assert request.failures == 1


def test_a_connection_failure_reaches_the_error_callback_once():
    client = _client()
    client.running = True
    client.add = lambda request: client.requests.add(request)
    successes = []
    errors = []
    client.get(
        'http://example.com',
        callback=lambda r, v: successes.append(v),
        error_callback=lambda r, status: errors.append(status),
    )
    (request,) = client.requests
    handle = SimpleNamespace(request=request)
    client.curl.info_read_result = (
        0,
        [],
        [(handle, pycurl.E_COULDNT_RESOLVE_HOST, 'Could not resolve host')],
    )

    client.perform()

    assert errors == [0]
    assert successes == []
    assert request not in client.requests


def test_a_refused_connection_reaches_the_error_callback(monkeypatch):
    monkeypatch.setattr(httpclient.proxy_settings, 'uses_desktop_proxy', lambda: False)
    monkeypatch.setattr(httpclient.request, 'getproxies', lambda: {})
    # A port nothing listens on: curl fails without any HTTP response.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    client = HTTPClient()
    loop = GLib.MainLoop()
    errors = []
    client.get(
        'http://127.0.0.1:%d/' % port,
        callback=lambda r, v: loop.quit(),
        error_callback=lambda r, status: (errors.append(status), loop.quit()),
    )
    GLib.timeout_add(5000, loop.quit)

    loop.run()

    assert errors == [0]
    assert client.requests == set()


def test_an_error_callback_can_retry_straight_away(monkeypatch):
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: None)
    client = _client()
    client.running = True
    client.requests = {object() for _ in range(15)}
    retried = []

    def retry(request, status):
        if not retried:
            retried.append(status)
            client.get('http://example.com/again', callback=None)

    client.get('http://example.com', callback=None, error_callback=retry)
    request = next(r for r in client.requests if isinstance(r, HTTPRequest))
    handle = SimpleNamespace(request=request)
    client.curl.info_read_result = (0, [], [(handle, pycurl.E_COULDNT_CONNECT, 'refused')])

    assert client.perform() is True

    assert retried == [0]
    assert any(
        isinstance(r, HTTPRequest) and r.url == 'http://example.com/again' for r in client.requests
    )


def test_a_request_added_from_a_callback_keeps_the_current_pump(monkeypatch):
    scheduled = []
    monkeypatch.setattr(GLib, 'timeout_add', lambda interval, func: scheduled.append(func))
    client = _client()
    client.running = True
    client.get(
        'http://example.com',
        callback=None,
        error_callback=lambda r, status: client.get('http://example.com/again', callback=None),
    )
    (request,) = client.requests
    client.curl.info_read_result = (
        0,
        [],
        [(SimpleNamespace(request=request), pycurl.E_COULDNT_CONNECT, 'refused')],
    )

    assert client.perform() is True
    assert scheduled == []

    (retry,) = client.requests
    client.curl.info_read_result = (
        0,
        [],
        [(SimpleNamespace(request=retry), pycurl.E_COULDNT_CONNECT, 'refused')],
    )
    assert client.perform() is False
    assert client.running is False


def test_close_failed_request_logs_the_url_alongside_the_error(caplog):
    client = _client()
    request = _FakeRequest(url='http://example.com/unit')
    handle = SimpleNamespace(request=request)
    client.requests = {request}

    with caplog.at_level('DEBUG'):
        client.close_failed_request((handle, 42, 'timed out'))

    assert 'http://example.com/unit' in caplog.text
    assert 'timed out' in caplog.text


# HTTPClient.get()


def test_get_queues_a_request_and_wires_only_the_given_callbacks():
    client = _client()
    added = []
    client.add = lambda request: added.append(request)
    success_calls = []

    client.get('http://example.com', callback=lambda r, v: success_calls.append(v))

    request = added[0]
    request.emit('http-success', b'ok')
    request.emit('http-redirect', b'ok')
    assert success_calls == [b'ok', b'ok']

    request.emit('http-client-error', 404)  # must not raise with no error_callback


def test_get_wires_the_error_callback_to_both_client_and_server_errors():
    client = _client()
    added = []
    client.add = lambda request: added.append(request)
    errors = []

    client.get('http://example.com', callback=None, error_callback=lambda r, v: errors.append(v))

    request = added[0]
    request.emit('http-client-error', 404)
    request.emit('http-server-error', 500)
    assert errors == [404, 500]


def test_get_sends_an_if_none_match_header_when_an_etag_is_given():
    client = _client()
    added = []
    client.add = lambda request: added.append(request)

    client.get('http://example.com', callback=None, etag='abc123')

    assert added[0].headers == ['If-None-Match: "abc123"']


def test_get_adds_extra_headers_and_returns_the_request():
    client = _client()
    added = []
    client.add = lambda request: added.append(request)

    request = client.get(
        'http://example.com', callback=None, etag='abc', headers=['Range: bytes=-10']
    )

    assert request is added[0]
    assert request.headers == ['Range: bytes=-10', 'If-None-Match: "abc"']


def test_a_request_caps_the_reply_size(monkeypatch):
    monkeypatch.setattr('virtaal.support.httpclient.pycurl.Curl', _RecordingCurl)

    assert (
        HTTPRequest('http://example.com', max_size=100).curl.opts[pycurl.MAXFILESIZE_LARGE] == 100
    )
    assert pycurl.MAXFILESIZE_LARGE not in HTTPRequest('http://example.com').curl.opts


def test_response_header_reads_the_last_reply_after_a_redirect():
    req = HTTPRequest('http://example.com')
    req.result_headers.write(
        b'HTTP/1.1 302 Found\r\nETag: "old"\r\nLast-Modified: Mon\r\n\r\n'
        b'HTTP/1.1 206 Partial Content\r\netag: "new"\r\nContent-Range: bytes 0-1/9\r\n'
    )

    assert req.response_header('ETag') == '"new"'
    assert req.response_header('content-range') == 'bytes 0-1/9'
    # Only the redirect had one.
    assert req.response_header('Last-Modified') is None


# set_virtaal_useragent()


def test_set_virtaal_useragent_is_idempotent_once_already_set():
    client = HTTPClient()
    client.user_agent = 'Virtaal/1.0 (custom)'

    client.set_virtaal_useragent()

    assert client.user_agent == 'Virtaal/1.0 (custom)'


def test_set_virtaal_useragent_ends_with_the_build_type_and_ci_service(monkeypatch):
    from virtaal.support import httpclient

    monkeypatch.setattr(httpclient.platform, 'build_type', lambda: 'frozen')
    monkeypatch.setattr(httpclient.platform, 'ci_name', lambda: 'github-actions')
    monkeypatch.setattr(httpclient.platform, 'is_test_instance', lambda: False)
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert client.user_agent.startswith('Virtaal/')
    assert client.user_agent.endswith(') Build/frozen CI/github-actions')


def test_set_virtaal_useragent_leaves_out_ci_outside_ci(monkeypatch):
    from virtaal.support import httpclient

    monkeypatch.setattr(httpclient.platform, 'build_type', lambda: 'source')
    monkeypatch.setattr(httpclient.platform, 'ci_name', lambda: None)
    monkeypatch.setattr(httpclient.platform, 'is_test_instance', lambda: False)
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert client.user_agent.endswith(') Build/source')


def test_set_virtaal_useragent_marks_a_test_instance(monkeypatch):
    from virtaal.support import httpclient

    monkeypatch.setattr(httpclient.platform, 'build_type', lambda: 'source')
    monkeypatch.setattr(httpclient.platform, 'ci_name', lambda: None)
    monkeypatch.setattr(httpclient.platform, 'is_test_instance', lambda: True)
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert client.user_agent.endswith(') Build/source Test/instance')


@pytest.mark.parametrize(
    'contents, expected',
    [
        (
            'PRETTY_NAME="Ubuntu 24.04.1 LTS"\nNAME="Ubuntu"\nVERSION_ID="24.04"\n'
            'VERSION="24.04.1 LTS (Noble Numbat)"\nVERSION_CODENAME=noble\n',
            '(linux; Ubuntu 24.04)',
        ),
        (
            'NAME="Fedora Linux"\nVERSION="41 (Workstation Edition)"\nVERSION_ID=41\n'
            'VERSION_CODENAME=""\n',
            '(linux; Fedora Linux 41)',
        ),
        ('NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nBUILD_ID=rolling\n', '(linux; Arch Linux)'),
    ],
)
def test_set_virtaal_useragent_reads_the_distro_from_os_release(
    monkeypatch, tmp_path, contents, expected
):
    monkeypatch.setattr(sys, 'platform', 'linux')
    os_release = tmp_path / 'os-release'
    os_release.write_text(contents)
    real_open = builtins.open
    monkeypatch.setattr(os.path, 'isfile', lambda path: path == '/etc/os-release')
    monkeypatch.setattr(builtins, 'open', lambda path, *a, **k: real_open(str(os_release)))
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert expected in client.user_agent
    assert client.user_agent.startswith('Virtaal/')


def test_set_virtaal_useragent_survives_a_malformed_release_file(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(os.path, 'isfile', lambda path: path == '/etc/os-release')
    monkeypatch.setattr(
        builtins, 'open', lambda path, *a, **k: (_ for _ in ()).throw(OSError('boom'))
    )
    client = HTTPClient()

    client.set_virtaal_useragent()  # must not raise

    assert client.user_agent.startswith('Virtaal/')


@pytest.mark.parametrize(
    'line, expected',
    [
        ('CentOS release 6.10 (Final)', '(linux; CentOS 6.10)'),
        ('Fedora release 41 (Forty One)', '(linux; Fedora 41)'),
        ('CentOS Linux release 7.9.2009 (Core)', '(linux; CentOS Linux 7.9.2009)'),
        (
            'Red Hat Enterprise Linux release 9.4 (Plow)',
            '(linux; Red Hat Enterprise Linux 9.4)',
        ),
        (
            'Amazon Linux release 2023.6.20241010 (Amazon Linux)',
            '(linux; Amazon Linux 2023.6.20241010)',
        ),
        ('Amazon Linux AMI release 2018.03', '(linux; Amazon Linux AMI 2018.03)'),
        ('Mystery Linux 1.0', '(linux)'),
    ],
)
def test_set_virtaal_useragent_reads_the_distro_from_system_release(
    monkeypatch, tmp_path, line, expected
):
    # Only reached on systems without os-release or lsb-release.
    monkeypatch.setattr(sys, 'platform', 'linux')
    system_release = tmp_path / 'system-release'
    system_release.write_text(line + '\n')
    real_open = builtins.open
    monkeypatch.setattr(os.path, 'isfile', lambda path: path == '/etc/system-release')
    monkeypatch.setattr(builtins, 'open', lambda path, *a, **k: real_open(str(system_release)))
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert expected in client.user_agent


@pytest.mark.parametrize(
    'version, expected',
    [
        ((6, 1, 7601), '(win32; Windows 7)'),
        ((10, 0, 19045), '(win32; Windows 10)'),
        ((10, 0, 21999), '(win32; Windows 10)'),
        ((10, 0, 22000), '(win32; Windows 11)'),
        ((10, 0, 22631), '(win32; Windows 11)'),
    ],
)
def test_set_virtaal_useragent_maps_a_known_windows_version(monkeypatch, version, expected):
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(sys, 'getwindowsversion', lambda: version, raising=False)
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert expected in client.user_agent


def test_set_virtaal_useragent_on_an_unrecognized_windows_version_omits_the_name(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(sys, 'getwindowsversion', lambda: (99, 9, 0), raising=False)
    client = HTTPClient()

    client.set_virtaal_useragent()  # must not raise

    assert client.user_agent.startswith('Virtaal/')


def test_set_virtaal_useragent_on_macos_includes_the_release(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    client = HTTPClient()

    client.set_virtaal_useragent()

    assert client.user_agent.startswith('Virtaal/')
    assert 'darwin' in client.user_agent


def test_loggable_url_masks_secret_query_values():
    url = 'https://translation.googleapis.com/language/translate/v2?key=SECRET123&q=hi&target=af'

    logged = httpclient.loggable_url(url)

    assert 'SECRET123' not in logged
    assert 'q=hi' in logged and 'target=af' in logged


def test_loggable_url_leaves_a_url_without_secrets_alone():
    url = 'https://amagama-live.translatehouse.org/api/v1/en/af/unit/Open?x=1'

    assert httpclient.loggable_url(url) == url


@pytest.mark.parametrize(
    'url, logged',
    [
        ('https://ann:SECRET123@example.com:8080/tm?q=hi', 'https://***@example.com:8080/tm?q=hi'),
        ('https://SECRET123@example.com/v2?key=SECRET123', 'https://***@example.com/v2?key=***'),
        # urlsplit refuses an unclosed IPv6 bracket
        ('https://[example.com/v2?key=SECRET123', '***'),
    ],
)
def test_loggable_url_masks_credentials(url, logged):
    assert httpclient.loggable_url(url) == logged


def test_a_failed_request_logs_no_api_key(caplog):
    client = httpclient.HTTPClient()

    class _Request:
        url = 'https://example.com/v2?api_key=SECRET123'

        def handle_failure(self, reason=None):
            pass

    request = _Request()
    handle = SimpleNamespace(request=request)
    client.requests.add(request)
    client.curl = SimpleNamespace(remove_handle=lambda h: None)

    with caplog.at_level(logging.DEBUG):
        client.close_failed_request((handle, 7, 'could not connect'))

    assert 'SECRET123' not in caplog.text
    assert 'could not connect' in caplog.text
