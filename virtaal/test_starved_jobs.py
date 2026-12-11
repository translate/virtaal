#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os

import pytest

TESTING = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devsupport", "testing"
)


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location(
        "starved_jobs", os.path.join(TESTING, "starved_jobs.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(check, run_id):
    """Jobs of a recorded main push run, steps cut to their conclusions."""
    with open(os.path.join(TESTING, "ci-runs", "%s.jsonl" % run_id), encoding="utf-8") as f:
        return check.load_jobs(f)


def test_only_jobs_without_a_runner(check):
    """Two macOS legs never got a runner; macos and core checks failed with them."""
    assert check.verdict(_run(check, 48636636467)) == (
        "rerun",
        [
            "build-macos-app (macos-15, arm64): no runner",
            "test-macos (macos-latest): no runner",
        ],
    )


def test_real_failure_beside_one_without_a_runner(check):
    assert check.verdict(_run(check, 47386969208)) == (
        "keep",
        [
            "test-macos (macos-latest): no runner",
            "build-flatpak (ubuntu-24.04-arm, aarch64): failure",
            "build-flatpak (ubuntu-24.04, x86_64): failure",
        ],
    )


def test_real_failure_only(check):
    assert check.verdict(_run(check, 48489375148)) == (
        "keep",
        [
            "build-flatpak (ubuntu-24.04-arm, aarch64): failure",
        ],
    )


def test_cancelled_after_it_started(check):
    """The x86_64 build timed out in its Homebrew step: it had a runner."""
    assert check.verdict(_run(check, 48388197705)) == (
        "keep",
        [
            "build-macos-app (macos-15, arm64): no runner",
            "build-macos-app (macos-15-intel, x86_64): cancelled",
        ],
    )


def test_endpoint_failure_alone(check):
    jobs = [
        {
            "name": "test (3.13)",
            "status": "completed",
            "conclusion": "success",
            "runner_id": 1,
            "steps": [{"conclusion": "success"}],
        },
        {
            "name": "core checks",
            "status": "completed",
            "conclusion": "failure",
            "runner_id": 2,
            "steps": [{"conclusion": "failure"}],
        },
    ]
    assert check.verdict(jobs) == ("keep", [])


def test_skipped_jobs_have_no_runner_either(check):
    jobs = [
        {
            "name": "release",
            "status": "completed",
            "conclusion": "skipped",
            "runner_id": None,
            "steps": [],
        }
    ]
    assert check.verdict(jobs) == ("keep", [])


def test_main_prints_the_verdict(check, capsys):
    path = os.path.join(TESTING, "ci-runs", "48636636467.jsonl")
    assert check.main(["starved_jobs.py", path]) == 0
    out, err = capsys.readouterr()
    assert out == "rerun\n"
    assert "test-macos (macos-latest): no runner" in err
