#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.


def label(code):
    if isinstance(code, str):
        return ('~', 0, code)  # built-in functions ('~' sorts at the end)
    else:
        return '%s %s:%d' % (code.co_name, code.co_filename, code.co_firstlineno)


class KCacheGrind:
    def __init__(self, profiler):
        self.data = profiler.getstats()
        self.out_file = None

    def output(self, out_file):
        self.out_file = out_file
        print('events: Ticks', file=out_file)
        self._print_summary()
        for entry in self.data:
            self._entry(entry)

    def _print_summary(self):
        max_cost = 0
        for entry in self.data:
            totaltime = int(entry.totaltime * 1000)
            max_cost = max(max_cost, totaltime)
        print('summary: %d' % (max_cost,), file=self.out_file)

    def _entry(self, entry):
        out_file = self.out_file
        code = entry.code
        inlinetime = int(entry.inlinetime * 1000)
        # print('ob=%s' % (code.co_filename,), file=out_file)
        if isinstance(code, str):
            print('fi=~', file=out_file)
        else:
            print('fi=%s' % (code.co_filename,), file=out_file)
        print('fn=%s' % (label(code),), file=out_file)
        if isinstance(code, str):
            print('0 ', inlinetime, file=out_file)
        else:
            print('%d %d' % (code.co_firstlineno, inlinetime), file=out_file)
        # recursive calls are counted in entry.calls
        if entry.calls:
            calls = entry.calls
        else:
            calls = []
        if isinstance(code, str):
            lineno = 0
        else:
            lineno = code.co_firstlineno
        for subentry in calls:
            self._subentry(lineno, subentry)
        print(file=out_file)

    def _subentry(self, lineno, subentry):
        out_file = self.out_file
        code = subentry.code
        totaltime = int(subentry.totaltime * 1000)
        # print('cob=%s' % (code.co_filename,), file=out_file)
        print('cfn=%s' % (label(code),), file=out_file)
        if isinstance(code, str):
            print('cfi=~', file=out_file)
            print('calls=%d 0' % (subentry.callcount,), file=out_file)
        else:
            print('cfi=%s' % (code.co_filename,), file=out_file)
            print('calls=%d %d' % (subentry.callcount, code.co_firstlineno), file=out_file)
        print('%d %d' % (lineno, totaltime), file=out_file)


def profile_func(filename=None, mode='w+'):
    """Function/method decorator that will cause only the decorated callable
    to be profiled (with a C{KCacheGrind} profiler) and saved to the
    specified file.

    @type  filename: str
    @param filename: The filename to write the profile to. If not specified
        the decorated function's name is used, followed by "_func.profile".
    @type  mode: str
    @param mode: The mode in which to open C{filename}. Default is 'w+'."""

    def proffunc(f):
        def profiled_func(*args, **kwargs):
            import contextlib
            import cProfile
            import logging

            logging.info('Profiling function %s' % (f.__name__))

            profile_filename = filename or '%s_func.profile' % (f.__name__)
            with contextlib.ExitStack() as stack:
                # Only opening the file is guarded: errors from f propagate.
                try:
                    profile_file = stack.enter_context(
                        open(profile_filename, mode, encoding='utf-8')
                    )
                except OSError:
                    # Developer tooling: a plain message, and the call still runs.
                    logging.exception(
                        "Could not open profile file '%s'; running %s unprofiled",
                        profile_filename,
                        f.__name__,
                    )
                    return f(*args, **kwargs)
                profiler = cProfile.Profile()
                retval = profiler.runcall(f, *args, **kwargs)
                KCacheGrind(profiler).output(profile_file)
            return retval

        return profiled_func

    return proffunc
