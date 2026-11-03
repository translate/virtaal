#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import pytest

from virtaal.support.background_downloader import BackgroundDownloader, FilesDownloader


def test_without_a_client_it_makes_one_with_virtaals_user_agent(monkeypatch):
    import virtaal.support.httpclient as httpclient

    made = []

    class _Client:
        def set_virtaal_useragent(self):
            made.append(self)

    monkeypatch.setattr(httpclient, 'HTTPClient', _Client)

    downloader = BackgroundDownloader('af-ZA')

    assert made == [downloader._client]
    assert downloader.locale_code == 'af_ZA'


def test_a_files_downloader_must_name_its_default_folder():
    with pytest.raises(NotImplementedError):
        FilesDownloader('af_ZA', client=object())._default_target_dir()
