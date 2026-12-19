#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Links to Virtaal's documentation on Read the Docs."""

import re

from virtaal import __version__

DOCS_ROOT = 'https://docs.translatehouse.org/projects/virtaal/en/'


def docs_url(page=''):
    """The URL of page in the docs for this build: a release's own
    X.Y.x branch, or for any other build (-devN, alpha, beta, rc) the
    latest docs, built from main."""
    release = re.fullmatch(r'(\d+)\.(\d+)\.\d+', __version__.ver)
    version = '%s.%s.x' % release.groups() if release else 'latest'
    return '%s%s/%s' % (DOCS_ROOT, version, page)
