#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import json
import os

import pytest

SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "devsupport",
    "testing",
    "check_job_legs.py",
)


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_job_legs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _job(name, conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion}


GREEN = [
    _job("test-macos (macos-15)"),
    _job("test-macos (macos-latest)"),
    _job("build-macos-app (macos-15, arm64)"),
    _job("build-macos-app (macos-15-intel, x86_64)"),
    _job("test (3.13)"),
    _job("test-distro"),
    _job("macos", None, "in_progress"),
]


def test_all_legs_succeeded(check):
    assert check.problems(GREEN, ["test-macos", "build-macos-app"]) == []


def test_cancelled_leg_without_runner(check):
    """Merge-queue run 45457581346: one build leg never got a runner."""
    jobs = GREEN[:2] + [_job("build-macos-app (macos-15, arm64)", "cancelled")] + GREEN[3:]
    assert check.problems(jobs, ["test-macos", "build-macos-app"]) == [
        "build-macos-app (macos-15, arm64): cancelled"
    ]


@pytest.mark.parametrize("conclusion", ["failure", "skipped", "timed_out", None])
def test_leg_not_successful(check, conclusion):
    jobs = [
        _job("test-macos (macos-15)", conclusion, "completed" if conclusion else "queued"),
        _job("test-macos (macos-latest)"),
    ]
    assert len(check.problems(jobs, ["test-macos"])) == 1


def test_job_missing(check):
    assert check.problems(GREEN, ["build-flatpak"]) == ["build-flatpak: no jobs in this run"]


def test_name_prefix_is_not_a_leg(check):
    """`test` matches "test (3.13)", not test-distro or test-macos legs."""
    jobs = GREEN + [_job("test-distro (x)", "failure")]
    assert check.problems(jobs, ["test"]) == []
    assert check.problems(jobs, ["test-distro"]) == ["test-distro (x): failure"]


def test_load_paginated_pages_and_lines(check):
    pages = (
        json.dumps({"total_count": 3, "jobs": GREEN[:2]}) + "\n" + json.dumps({"jobs": GREEN[2:3]})
    )
    assert check.load_jobs(pages) == GREEN[:3]
    lines = "\n".join(json.dumps(job) for job in GREEN[:2]) + "\n"
    assert check.load_jobs(lines) == GREEN[:2]


def test_main_exit_status(check, tmp_path, capsys):
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps({"jobs": GREEN}), encoding="utf-8")
    assert check.main(["x", str(path), "test-macos", "build-macos-app"]) == 0
    path.write_text(
        json.dumps({"jobs": [_job("test-macos (macos-15)", "cancelled")]}), encoding="utf-8"
    )
    assert check.main(["x", str(path), "test-macos"]) == 1
    assert "::error::test-macos (macos-15): cancelled" in capsys.readouterr().out


def _unstarted(name):
    """A leg GitHub cancelled before any runner picked it up (run 51116069851)."""
    return {
        "name": name,
        "status": "completed",
        "conclusion": "cancelled",
        "runner_name": "",
        "runner_id": 0,
        "steps": [],
    }


def _started(name, conclusion):
    return {
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "runner_name": "GitHub Actions 1000225115",
        "runner_id": 1000225115,
        "steps": [{"name": "Set up job", "status": "completed", "conclusion": "success"}],
    }


def test_unstarted_leg_allowed_warns(check):
    jobs = [_unstarted("test-macos (macos-15)"), _job("test-macos (macos-latest)")]
    assert check.problems(jobs, ["test-macos"], ["test-macos"]) == []
    assert check.unstarted(jobs, ["test-macos"], ["test-macos"]) == [
        "test-macos (macos-15): no runner picked it up, so it never ran"
    ]


def test_unstarted_leg_of_other_job_fails(check):
    """Only the named jobs are allowed: build-macos-app still has to run."""
    jobs = [_job("test-macos (macos-15)"), _unstarted("build-macos-app (macos-15, arm64)")]
    names = ["test-macos", "build-macos-app"]
    assert check.problems(jobs, names, ["test-macos"]) == [
        "build-macos-app (macos-15, arm64): cancelled"
    ]
    assert check.unstarted(jobs, names, ["test-macos"]) == []


def test_pull_request_run_51293615250(check):
    """No arm64 runner for either test-macos leg or the arm64 build."""
    jobs = [
        _started("macos-scope", "success"),
        _unstarted("build-macos-app (macos-15, arm64, homebrew)"),
        _started("build-macos-app (macos-15-intel, x86_64, macports)", "success"),
        _unstarted("test-macos (macos-latest)"),
        _unstarted("test-macos (macos-15)"),
    ]
    names = ["test-macos", "build-macos-app"]
    assert check.problems(jobs, names, ["test-macos"]) == [
        "build-macos-app (macos-15, arm64, homebrew): cancelled"
    ]
    assert len(check.unstarted(jobs, names, ["test-macos"])) == 2
    assert check.problems(jobs, ["macos-scope", "test-macos"], ["test-macos"]) == []


# The macos gate's allow-unstarted: build-macos-app only on pull_request
# and merge_group, so main and tags still need every build leg.
ALLOW_PR = ["test-macos", "build-macos-app"]
ALLOW_PUSH = ["test-macos"]


def test_pull_request_run_51078279084(check):
    """Every arm64 leg dropped; the Intel build ran."""
    jobs = [
        _started("macos-scope", "success"),
        _unstarted("build-macos-app (macos-15, arm64, homebrew)"),
        _unstarted("test-macos (macos-15)"),
        _started("build-macos-app (macos-15-intel, x86_64, macports)", "success"),
        _unstarted("test-macos (macos-latest)"),
    ]
    names = ["test-macos", "build-macos-app"]
    assert check.problems(jobs, names, ALLOW_PR) == []
    assert check.unstarted(jobs, names, ALLOW_PR) == [
        "test-macos (macos-15): no runner picked it up, so it never ran",
        "test-macos (macos-latest): no runner picked it up, so it never ran",
        "build-macos-app (macos-15, arm64, homebrew): no runner picked it up, so it never ran",
    ]
    assert check.problems(jobs, names, ALLOW_PUSH) == [
        "build-macos-app (macos-15, arm64, homebrew): cancelled"
    ]


@pytest.mark.parametrize("allow", [ALLOW_PR, ALLOW_PUSH])
@pytest.mark.parametrize("conclusion", ["cancelled", "failure", "timed_out"])
def test_started_build_leg_not_successful_fails(check, allow, conclusion):
    jobs = [
        _started("build-macos-app (macos-15, arm64, homebrew)", conclusion),
        _started("build-macos-app (macos-15-intel, x86_64, macports)", "success"),
    ]
    assert check.problems(jobs, ["build-macos-app"], allow) == [
        "build-macos-app (macos-15, arm64, homebrew): %s" % conclusion
    ]


def test_unstarted_leg_not_allowed_fails(check):
    jobs = [_unstarted("test-macos (macos-15)")]
    assert check.problems(jobs, ["test-macos"]) == ["test-macos (macos-15): cancelled"]


@pytest.mark.parametrize("conclusion", ["cancelled", "failure", "timed_out"])
def test_started_leg_not_successful_fails(check, conclusion):
    """A leg that ran and then failed, timed out or was cancelled blocks."""
    jobs = [_started("test-macos (macos-15)", conclusion), _job("test-macos (macos-latest)")]
    assert check.problems(jobs, ["test-macos"], ["test-macos"]) == [
        "test-macos (macos-15): %s" % conclusion
    ]
    assert check.unstarted(jobs, ["test-macos"], ["test-macos"]) == []


def test_runner_without_steps_fails(check):
    """Not "never started" once a runner has the leg."""
    job = dict(_unstarted("test-macos (macos-15)"), runner_name="GitHub Actions 1")
    assert check.problems([job], ["test-macos"], ["test-macos"]) == [
        "test-macos (macos-15): cancelled"
    ]


def test_all_legs_unstarted_passes_with_warnings(check, tmp_path, capsys):
    """Merge-queue run 51137892596: neither test-macos leg got a runner."""
    jobs = [
        _unstarted("test-macos (macos-15)"),
        _unstarted("test-macos (macos-latest)"),
        _started("build-macos-app (macos-15, arm64, homebrew)", "success"),
    ]
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    argv = ["x", "--allow-unstarted", "test-macos", str(path), "test-macos", "build-macos-app"]
    assert check.main(argv) == 0
    out = capsys.readouterr().out
    assert "::warning::test-macos (macos-15): no runner picked it up" in out
    assert "::warning::test-macos (macos-latest): no runner picked it up" in out
    assert "::error::" not in out
    assert check.main(["x", str(path), "test-macos", "build-macos-app"]) == 1


def _skipped(name):
    """A job its `if:` skipped (main push run 51258454664's test-macos)."""
    return {
        "name": name,
        "status": "completed",
        "conclusion": "skipped",
        "runner_name": None,
        "steps": [],
    }


# Main push run 51258454664: the merge queue had tested the commit, so
# test-macos was skipped. A pull request with no macOS file skips it too.
SKIPPED_TEST_MACOS = [
    _started("pre-commit", "success"),
    _started("docs-and-translations", "success"),
    _started("appdata-screenshots", "success"),
    _started("test (3.11)", "success"),
    _started("test (3.15)", "success"),
    _started("test-windows", "success"),
    _started("macos-scope", "success"),
    _skipped("test-macos"),
]
CORE_CHECKS = [
    "pre-commit",
    "docs-and-translations",
    "appdata-screenshots",
    "test",
    "test-windows",
    "macos-scope",
    "test-macos",
]


def test_expected_test_macos_skip_passes(check):
    """core checks leaves test-macos out when its skip is by design."""
    names = [name for name in CORE_CHECKS if name != "test-macos"]
    assert check.problems(SKIPPED_TEST_MACOS, names, ["test-macos"]) == []
    # The macos gate checks only macos-scope on such a pull request.
    assert check.problems(SKIPPED_TEST_MACOS, ["macos-scope"], ["test-macos"]) == []


def test_unexpected_test_macos_skip_fails(check):
    """In the merge queue, or on a push it hasn't tested, a skip fails."""
    assert check.problems(SKIPPED_TEST_MACOS, CORE_CHECKS, ["test-macos"]) == [
        "test-macos: skipped"
    ]
    assert check.unstarted(SKIPPED_TEST_MACOS, CORE_CHECKS, ["test-macos"]) == []
