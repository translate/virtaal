#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Fail unless every leg of the named CI jobs succeeded.

A matrix job's combined `needs.<job>.result` can be `success` while one
of its legs was cancelled, e.g. a leg no runner picked up. Endpoint jobs
read each leg's own conclusion from the jobs API instead:

    gh api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/jobs?filter=latest&per_page=100" \\
        --paginate > jobs.json
    python3 check_job_legs.py jobs.json test-macos build-macos-app

A job's legs are the jobs named JOB or "JOB (...)". A job with no legs
in the run fails too. A leg of a job named with --allow-unstarted that
GitHub cancelled before any runner picked it up only warns."""

import argparse
import json
import sys


def load_jobs(text):
    """Jobs from the API's response pages, a jobs list or one job per line."""
    decoder = json.JSONDecoder()
    jobs = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos == len(text):
            return jobs
        value, pos = decoder.raw_decode(text, pos)
        if isinstance(value, dict) and 'jobs' in value:
            jobs.extend(value['jobs'])
        elif isinstance(value, list):
            jobs.extend(value)
        else:
            jobs.append(value)


def legs(jobs, name):
    return [job for job in jobs if job['name'] == name or job['name'].startswith(name + ' (')]


def never_started(job):
    """Cancelled with no runner and no steps: GitHub found no runner for it."""
    return (
        job.get('conclusion') == 'cancelled' and not job.get('runner_name') and not job.get('steps')
    )


def problems(jobs, names, allow_unstarted=()):
    """One message per named job with no legs or a leg that didn't succeed."""
    found = []
    for name in names:
        matched = legs(jobs, name)
        if not matched:
            found.append('%s: no jobs in this run' % name)
        for job in matched:
            if job.get('conclusion') == 'success':
                continue
            if name in allow_unstarted and never_started(job):
                continue
            found.append('%s: %s' % (job['name'], job.get('conclusion') or job.get('status')))
    return found


def unstarted(jobs, names, allow_unstarted):
    """One message per never-started leg of the allowed jobs."""
    return [
        '%s: no runner picked it up, so it never ran' % job['name']
        for name in names
        if name in allow_unstarted
        for job in legs(jobs, name)
        if never_started(job)
    ]


def main(argv):
    parser = argparse.ArgumentParser(prog='check_job_legs.py')
    parser.add_argument('--allow-unstarted', action='append', default=[], metavar='JOB')
    parser.add_argument('jobs_json')
    parser.add_argument('job', nargs='+')
    args = parser.parse_args(argv[1:])
    with open(args.jobs_json, encoding='utf-8') as f:
        jobs = load_jobs(f.read())
    found = problems(jobs, args.job, args.allow_unstarted)
    for message in unstarted(jobs, args.job, args.allow_unstarted):
        print('::warning::%s' % message)
    for message in found:
        print('::error::%s' % message)
    if not found:
        print('No leg of %s failed.' % ', '.join(args.job))
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
