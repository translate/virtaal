#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Read native-versions.toml.

native_versions.py get NAME KEY     print a pin's value"""

import sys
import tomllib
from pathlib import Path

PINS = Path(__file__).resolve().parent / 'native-versions.toml'


def load(path=PINS):
    with open(path, 'rb') as f:
        pins = tomllib.load(f)
    for name, pin in pins.items():
        if not isinstance(pin, dict) or not isinstance(pin.get('version'), str):
            raise ValueError('%s: no version' % name)
    return pins


def get(pins, name, key):
    value = pins.get(name, {}).get(key)
    if not isinstance(value, str):
        sys.exit('native-versions.toml has no string %s.%s' % (name, key))
    return value


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[0] == 'get':
        print(get(load(), args[1], args[2]))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
