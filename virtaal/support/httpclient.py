#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import collections
import logging
from io import BytesIO
from urllib import parse, request

import certifi
import pycurl
from gi.repository import GLib, GObject

from virtaal.common.gobjectwrapper import GObjectWrapper
from virtaal.common.platform import platform
from virtaal.common.utils import encodable
from virtaal.support import proxy as proxy_settings

_SECRET_PARAMS = {'key', 'api_key', 'apikey', 'auth_key', 'token', 'access_token'}


def loggable_url(url):
    """url with its user:password@ and the values of secret query
    parameters (API keys) masked, or only *** if it can't be parsed."""
    try:
        parts = parse.urlsplit(url)
    except ValueError:
        return '***'
    changed = False
    if '@' in parts.netloc:
        parts = parts._replace(netloc='***@' + parts.netloc.rpartition('@')[2])
        changed = True
    pairs = parse.parse_qsl(parts.query, keep_blank_values=True)
    if any(name.lower() in _SECRET_PARAMS for name, _value in pairs):
        masked = [
            (name, '***' if name.lower() in _SECRET_PARAMS else value) for name, value in pairs
        ]
        parts = parts._replace(query=parse.urlencode(masked, safe='*'))
        changed = True
    return parse.urlunsplit(parts) if changed else url


__all__ = ['HTTPClient', 'HTTPRequest', 'RESTRequest']


class HTTPRequest(GObjectWrapper):
    """Single HTTP request, blocking if used standalone."""

    __gtype_name__ = 'HttpClientRequest'
    __gsignals__ = {
        "http-success": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "http-redirect": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "http-client-error": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "http-server-error": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        # No reply at all: a timeout, a refused connection, ...
        "http-failed": (GObject.SignalFlags.RUN_LAST, None, (object,)),
    }

    def __init__(
        self,
        url,
        method='GET',
        data=None,
        headers=None,
        user_agent=None,
        follow_location=False,
        force_quiet=True,
        download=False,
        max_size=None,
    ):
        GObjectWrapper.__init__(self)
        self.result = BytesIO()
        self.result_headers = BytesIO()

        self.url = url
        self.method = method
        self.data = data
        self.headers = headers
        self.status = None

        # the actual curl request object
        self.curl = pycurl.Curl()
        if logging.root.level == logging.DEBUG and not force_quiet:
            self.curl.setopt(pycurl.VERBOSE, 1)

        self.curl.setopt(pycurl.WRITEFUNCTION, self.result.write)
        self.curl.setopt(pycurl.HEADERFUNCTION, self.result_headers.write)
        # We want to use gzip and deflate if possible:
        self.curl.setopt(pycurl.ENCODING, "")  # use all available encodings
        self.curl.setopt(pycurl.URL, self.url)
        self._configure_timeouts(download)
        if max_size:
            # Fails a reply announced as bigger, e.g. a whole file for a range.
            self.curl.setopt(pycurl.MAXFILESIZE_LARGE, max_size)
        self._configure_ca_bundle()
        self._configure_windows_tls_workaround()
        self._configure_method(method, data, headers, user_agent, follow_location)
        self._configure_proxy()

        # self reference required, because CurlMulti will only return
        # Curl handles
        self.curl.request = self

    def _configure_ca_bundle(self):
        self.curl.setopt(pycurl.CAINFO, certifi.where())

    def _configure_timeouts(self, download):
        self.curl.setopt(pycurl.CONNECTTIMEOUT, 10)
        if download:
            # Downloads can take long on a slow connection. Only abort
            # if it stalls (under 1 byte/s for 30s).
            self.curl.setopt(pycurl.LOW_SPEED_LIMIT, 1)
            self.curl.setopt(pycurl.LOW_SPEED_TIME, 30)
        else:
            self.curl.setopt(pycurl.TIMEOUT, 15)

    def _configure_windows_tls_workaround(self):
        if not platform.is_windows:
            return
        # curl's schannel (Windows-native TLS) backend treats being
        # unable to reach the CA's own revocation-check servers as
        # a hard failure. SSLOPT_NO_REVOKE disables that check;
        # curl only defines it for schannel, so it's a no-op elsewhere.
        # NO_REVOKE alone still isn't enough on a real Windows VM -
        # CRYPT_E_REVOKED still occurred live with it set. curl's
        # own docs list CURLSSLOPT_REVOKE_BEST_EFFORT (1<<3) as
        # needed alongside it for schannel specifically; pycurl
        # doesn't name this constant, hence the literal.
        self.curl.setopt(pycurl.SSL_OPTIONS, pycurl.SSLOPT_NO_REVOKE | 8)

    def _configure_method(self, method, data, headers, user_agent, follow_location):
        # let's set the HTTP request method
        if method == 'GET':
            self.curl.setopt(pycurl.HTTPGET, 1)
        elif method == 'POST':
            self.curl.setopt(pycurl.POST, 1)
        elif method == 'PUT':
            self.curl.setopt(pycurl.UPLOAD, 1)
        else:
            self.curl.setopt(pycurl.CUSTOMREQUEST, method)
        if data:
            if method == "PUT":
                self.data = BytesIO(data)
                self.curl.setopt(pycurl.READFUNCTION, self.data.read)
                self.curl.setopt(pycurl.INFILESIZE, len(self.data.getvalue()))
            else:
                self.curl.setopt(pycurl.POSTFIELDS, self.data)
                self.curl.setopt(pycurl.POSTFIELDSIZE, len(self.data))
        if headers:
            self.curl.setopt(pycurl.HTTPHEADER, headers)
        if user_agent:
            self.curl.setopt(pycurl.USERAGENT, user_agent)
        if follow_location:
            self.curl.setopt(pycurl.FOLLOWLOCATION, 1)

    def _configure_proxy(self):
        # '' connects directly: libcurl would otherwise use the proxy
        # environment variables, and ask the local TM server for full URLs.
        if proxy_settings.is_loopback(parse.urlsplit(self.url).hostname):
            self.curl.setopt(pycurl.PROXY, '')
        elif (
            proxy_settings.uses_desktop_proxy()
            and (proxy := proxy_settings.desktop_proxy(self.url)) is not None
        ):
            self.curl.setopt(pycurl.PROXY, proxy)
        else:
            # Proxy: let's be careful to isolate the protocol to ensure that we
            # support the case where http and https might use different proxies
            split_url = self.url.split('://', 1)
            if len(split_url) > 1:
                # We were able to get a protocol
                protocol, address = split_url
                split_result = parse.urlsplit('//' + address)
                host = split_result.hostname
                proxies = request.getproxies()
                if protocol in proxies and not request.proxy_bypass(host):
                    self.curl.setopt(pycurl.PROXY, proxies[protocol])

    def __repr__(self):
        return '<%s:%s>' % (self.method, loggable_url(self.get_effective_url()))

    def get_effective_url(self):
        return self.curl.getinfo(pycurl.EFFECTIVE_URL)

    def response_header(self, name):
        """The value of the last reply's last C{name} header, or None: a
        redirect's headers come first."""
        prefix = name.lower().encode('ascii') + b':'
        value = None
        for line in self.result_headers.getvalue().splitlines():
            if line.startswith(b'HTTP/'):
                value = None
            elif line.lower().startswith(prefix):
                value = line[len(prefix) :].strip().decode('latin-1')
        return value

    def handle_result(self):
        """called after http request is done"""
        self.status = self.curl.getinfo(pycurl.HTTP_CODE)

        if self.status >= 200 and self.status < 300:
            # 2xx indicated success
            self.emit("http-success", self.result.getvalue())
        elif self.status >= 300 and self.status < 400:
            # 3xx redirection
            self.emit("http-redirect", self.result.getvalue())
        elif self.status >= 400 and self.status < 500:
            # 4xx client error
            self.emit("http-client-error", self.status)
        else:
            # 5xx server error, or no usable HTTP response (0, 1xx)
            self.emit("http-server-error", self.status)

    def handle_failure(self, reason=None):
        """called when the request got no response (DNS, connection,
        timeout or TLS failure, or it was never queued): 'http-failed'
        with why. get()'s error_callback gets it as status 0."""
        self.status = 0
        self.emit("http-failed", reason)


class RESTRequest(HTTPRequest):
    """Single HTTP REST request, blocking if used standalone."""

    def __init__(
        self, url, id, method='GET', data=None, headers=None, user_agent=None, params=None
    ):
        super().__init__(url, method, data, headers, user_agent=user_agent, follow_location=True)

        url = self.url
        self.id = id
        if id:
            url += '/' + parse.quote(encodable(id).encode('utf-8'), safe='')

        if params:
            params = {k: encodable(v) if isinstance(v, str) else v for k, v in params.items()}
            url += '?' + parse.urlencode(params)

        self.curl.setopt(pycurl.URL, url)


class HTTPClient:
    """Non-blocking client that can handle multiple (asynchronous) HTTP requests."""

    MAX_ACTIVE = 16
    """The most requests sent at once; more wait their turn."""
    MAX_WAITING = 64
    """The most requests waiting their turn; more are refused."""

    def __init__(self):
        # state variable used to add and remove dispatcher to gtk event loop
        self.running = False

        # Since pycurl doesn't keep references to requests, requests
        # get garbage collected before they are done. We need to keep requests in
        # a set and destroy them manually. It holds those waiting too.
        self.requests = set()
        self._waiting = collections.deque()
        self.curl = pycurl.CurlMulti()
        self.user_agent = None

    def add(self, request):
        """add a request to the queue: sent now, or once one of the
        MAX_ACTIVE sent is answered.
        @returns: False if it was refused instead, the queue being full: it
        then fails from the main loop."""
        if self._active() < self.MAX_ACTIVE:
            self.curl.add_handle(request.curl)
        elif len(self._waiting) < self.MAX_WAITING:
            logging.debug('%s waits for a free connection', loggable_url(request.url))
            self._waiting.append(request)
        else:
            logging.warning('Too many web requests waiting: %s refused', loggable_url(request.url))
            # From the main loop: get() connects the callbacks after add().
            GLib.idle_add(self._fail_unqueued, request)
            return False
        self.requests.add(request)
        self.run()
        return True

    def _active(self):
        """How many requests were sent and not yet answered."""
        return len(self.requests) - len(self._waiting)

    def _start_waiting(self):
        """Send waiting requests while there is room."""
        while self._waiting and self._active() < self.MAX_ACTIVE:
            self.curl.add_handle(self._waiting.popleft().curl)

    def run(self):
        """client should not be running when request queue is empty"""
        if self.running:
            return
        GLib.timeout_add(100, self.perform)
        self.running = True

    def _fail_unqueued(self, request):
        logging.debug('%s: too many requests pending', loggable_url(request.url))
        request.handle_failure('too many requests pending')
        return False

    def close_request(self, handle):
        """finalize a successful request"""
        self.curl.remove_handle(handle)
        # First: a callback's own request may take its place.
        self.requests.remove(handle.request)
        handle.request.handle_result()

    def close_failed_request(self, fail_tuple):
        # fail_tuple is (handle, error_code, error_message)
        # see E_* constants in pycurl for error_code
        self.curl.remove_handle(fail_tuple[0])
        self.requests.remove(fail_tuple[0].request)
        logging.debug('%s: %s', loggable_url(fail_tuple[0].request.url), fail_tuple[2])
        fail_tuple[0].request.handle_failure(fail_tuple[2])

    def perform(self):
        """main event loop function, non blocking execution of all queued requests"""
        ret, num_handles = self.curl.perform()
        num, completed, failed = self.curl.info_read()
        [self.close_request(com) for com in completed]
        [self.close_failed_request(fail) for fail in failed]
        self._start_waiting()
        # A callback above may have sent a request: it keeps this running.
        if ret != pycurl.E_CALL_MULTI_PERFORM and num_handles == 0 and not self._active():
            self.running = False
            return False
        return True

    def get(
        self,
        url,
        callback,
        etag=None,
        error_callback=None,
        download=False,
        headers=None,
        max_size=None,
    ):
        """@returns: The request."""
        headers = list(headers or [])
        if etag:
            # See http://en.wikipedia.org/wiki/HTTP_ETag for more details about ETags
            headers.append('If-None-Match: "%s"' % (etag))
        request = HTTPRequest(
            url,
            headers=headers or None,
            user_agent=self.user_agent,
            follow_location=True,
            download=download,
            max_size=max_size,
        )
        self.add(request)

        if callback:
            request.connect('http-success', callback)
            request.connect('http-redirect', callback)
        if error_callback:
            request.connect('http-client-error', error_callback)
            request.connect('http-server-error', error_callback)
            # No response at all (#4865): status 0.
            request.connect('http-failed', lambda request, _reason: error_callback(request, 0))
        return request

    def set_virtaal_useragent(self):
        """Set a nice user agent indicating Virtaal, its version, how it
        was built, any CI service running it and whether it is a
        hand-testing instance, e.g.
        "Virtaal/1.0.0 (Ubuntu 24.04) Build/source CI/github-actions"."""
        if self.user_agent and self.user_agent.startswith('Virtaal'):
            return
        import sys

        from virtaal.__version__ import ver as version

        os_name = sys.platform
        if os_name.startswith('linux'):
            os_name = self._linux_platform_string(os_name)
        elif os_name.startswith('win'):
            os_name = self._windows_platform_string(os_name)
        elif os_name.startswith('darwin'):
            os_name = self._macos_platform_string(os_name)
        self.user_agent = 'Virtaal/%s (%s) Build/%s' % (version, os_name, platform.build_type())
        if platform.ci_name():
            self.user_agent += ' CI/%s' % platform.ci_name()
        if platform.is_test_instance():
            self.user_agent += ' Test/instance'

    def _linux_platform_string(self, platform):
        import os
        import re

        # All systems supporting systemd:
        if os.path.isfile('/etc/os-release'):
            try:
                with open('/etc/os-release', encoding='utf-8') as f:
                    lines = f.read().splitlines()
                fields = dict(line.split('=', 1) for line in lines if '=' in line)
                distro = fields.get('NAME', 'Linux').strip('"\'')
                distro_version = fields.get('VERSION_ID', '').strip('"\'')
                platform = ('%s; %s %s' % (platform, distro, distro_version)).rstrip()
            except Exception:
                pass

        # Debian, Ubuntu, Mandriva:
        elif os.path.isfile('/etc/lsb-release'):
            try:
                with open('/etc/lsb-release', encoding='utf-8') as f:
                    lines = f.read().splitlines()
                for line in lines:
                    if line.startswith('DISTRIB_DESCRIPTION'):
                        distro = line.split('=')[-1]
                        distro = distro.replace('"', '')
                        platform = '%s; %s' % (platform, distro)
            except Exception:
                pass
        # Fedora, RHEL:
        elif os.path.isfile('/etc/system-release'):
            try:
                with open('/etc/system-release', encoding='utf-8') as f:
                    lines = f.read().splitlines()
                for line in lines:
                    # "<name> release <version> [(<codename>)]"
                    match = re.match(r'\s*(.+?)\s+release\s+(\S+)', line)
                    if match:
                        platform = '%s; %s %s' % (platform, *match.groups())
                        break
            except Exception:
                pass
        return platform

    def _windows_platform_string(self, platform):
        import sys

        version = sys.getwindowsversion()
        major, minor = version[:2]
        # from http://msdn.microsoft.com/en-us/library/ms724833%28v=vs.85%29.aspx
        name_dict = {
            (5, 0): "Windows 2000",
            (5, 1): "Windows XP",
            (6, 0): "Windows Vista",  # Also Windows Server 2008
            (6, 1): "Windows 7",  # Also Windows Server 2008 R2
            (6, 2): "Windows 8",  # Also Windows Server 2012
            (6, 3): "Windows 8.1",  # Also Windows Server 2012 R2
            (10, 0): "Windows 10",
        }
        # (5, 2) includes XP Professional x64 Edition, Server 2003, Home Server, Server 2003 R2
        name = name_dict.get((major, minor), None)
        # Windows 11 still reports 10.0; build 22000 is its first.
        if (major, minor) == (10, 0) and version[2] >= 22000:
            name = 'Windows 11'
        if name:
            platform = '%s; %s' % (platform, name)
        return platform

    def _macos_platform_string(self, platform):
        import platform as plat

        release, versioninfo, machine = plat.mac_ver()
        return "%s; %s %s" % (platform, release, machine)
