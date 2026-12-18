#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and the
# AUTHORS.md file for copyright and authorship information.

import logging

import pytest

from devsupport.profiling import profile_func


def test_profile_func_logs_unwritable_file_without_name_error(tmp_path, caplog):
    missing = tmp_path / 'missing-dir' / 'out.profile'

    @profile_func(str(missing))
    def add(a, b):
        return a + b

    with caplog.at_level(logging.ERROR):
        result = add(1, 2)

    assert result is None
    assert "Could not open profile file '%s'" % missing in caplog.text


def test_profile_func_propagates_decorated_error(tmp_path):
    @profile_func(str(tmp_path / 'out.profile'))
    def fail():
        raise OSError('input file is missing')

    with pytest.raises(OSError, match='input file is missing'):
        fail()
