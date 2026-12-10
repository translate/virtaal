#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Print "rerun" if a failed CI run failed only through jobs no runner took.

A hosted image in short supply (macOS arm64) leaves a job waiting until
GitHub gives up and ends it with no runner and no steps; the endpoint
jobs checking it then fail too. Anything else that failed is a real
failure, and the verdict is "keep":

    gh api "repos/$GITHUB_REPOSITORY/actions/runs/$RUN_ID/jobs?filter=latest&per_page=100" \\
        --paginate --jq '.jobs[]' > jobs.jsonl
    python3 starved_jobs.py jobs.jsonl

The reasons go to stderr."""

import json
import sys

# ci.yml's jobs that only check other jobs' results.
ENDPOINTS = frozenset({'core checks', 'linux', 'macos', 'windows'})

PASSED = frozenset({'success', 'skipped', 'neutral'})


def load_jobs(lines):
    return [json.loads(line) for line in lines if line.strip()]


def starved(job):
    """Whether no runner ever took the job."""
    return (job.get('status') == 'completed'
            and job.get('conclusion') in ('cancelled', 'failure')
            and not job.get('steps')
            and not job.get('runner_id'))


def verdict(jobs):
    """("rerun" or "keep", one reason per failed job)."""
    failed = [job for job in jobs if job.get('conclusion') not in PASSED]
    no_runner = [job for job in failed if starved(job)]
    real = [job for job in failed
            if not starved(job) and job['name'] not in ENDPOINTS]
    reasons = ['%s: no runner' % job['name'] for job in no_runner]
    reasons += ['%s: %s' % (job['name'], job.get('conclusion') or job.get('status'))
                for job in real]
    return ('rerun' if no_runner and not real else 'keep'), reasons


def main(argv):
    if len(argv) != 2:
        print('usage: starved_jobs.py JOBS_JSONL', file=sys.stderr)
        return 2
    with open(argv[1], encoding='utf-8') as f:
        result, reasons = verdict(load_jobs(f))
    for reason in reasons:
        print(reason, file=sys.stderr)
    print(result)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
