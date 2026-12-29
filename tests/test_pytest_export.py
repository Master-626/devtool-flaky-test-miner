"""Check the suite property convention against an actual JUnit producer."""

import json
import os
import subprocess
import sys

from flake_miner.__main__ import main
from flake_miner.analysis import analyze
from flake_miner.inputs import read_report


def export(tmp_path, variable, jobs):
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="",
               PYTEST_PLUGINS="", TMPDIR=str(tmp_path))
    reports = []
    for job, expected in jobs:
        path = tmp_path / f"{job}.xml"
        result = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=no",
             "--rootdir=.", "--confcutdir=.", "--junitxml", path.name, "probe.py"],
            cwd=tmp_path, env=env | {variable: job}, capture_output=True, text=True, timeout=8, check=False,
        )
        assert result.returncode == expected, result.stdout + result.stderr
        reports.append(path)
    return reports


def test_pytest_suite_properties_separate_deterministic_job_results(tmp_path):
    # Keep the test ID and source identical. Only the synthetic job setting varies.
    (tmp_path / "probe.py").write_text(
        """import os

def test_format(record_testsuite_property):
    mode = os.environ["PROBE_MODE"]
    record_testsuite_property("git.commit", "probe-1")
    record_testsuite_property("storage.mode", mode)
    assert mode == "text"
""", encoding="utf-8")
    reports = export(tmp_path, "PROBE_MODE", [("text", 0), ("binary", 1)])

    pooled = analyze(r for path in reports for r in read_report(path))
    assert pooled["flaky_tests"][0]["flips"] == [{"commit": "probe-1", "passed": 1, "failed": 1}]
    grouped = analyze(r for path in reports for r in read_report(path, group_by=("storage-mode",)))
    assert not grouped["flaky_tests"] and grouped["summary"]["failed_attempts"] == 1
    disagreement, = grouped["matrix"]["disagreements"]
    assert disagreement["variants"] == [
        {"variant": {"storage_mode": "binary"}, "passed": 0, "failed": 1},
        {"variant": {"storage_mode": "text"}, "passed": 1, "failed": 0},
    ]


def test_multiline_exceptions_from_pytest_keep_distinct_clusters(tmp_path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"comparisons": [
        {"test": name, "commit": "v", "runs": ["a", "b"]}
        for name in ("probe::test_lock", "probe::test_wait")
    ]}), encoding="utf-8")
    (tmp_path / "probe.py").write_text(r"""import os
import pytest

@pytest.fixture(scope="session", autouse=True)
def label_job(record_testsuite_property):
    record_testsuite_property("run_id", os.environ["JOB"])

def test_wait():
    if os.environ["JOB"] == "b":
        raise TimeoutError("slow\nError details: 1")

def test_lock():
    if os.environ["JOB"] == "b":
        raise RuntimeError("deadlock\nError details: 2")
""", encoding="utf-8")
    reports = export(tmp_path, "JOB", [("a", 0), ("b", 1)])
    args = [*map(str, reports), "--commit", "v", "--fail-on-flaky"]
    assert main([*args, "-f", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["executions"] == 4
    assert report["summary"]["failed_attempts"] == report["comparison"]["mixed_tests"] == 2
    assert [row["signature"] for row in report["clusters"]] == ["runtimeerror: deadlock", "timeouterror: slow"]
    hints = {"probe::test_lock": "Concurrency", "probe::test_wait": "Timing"}
    assert {row["test"]: row["suspected_cause"] for row in report["flaky_tests"]} == hints
    assert main(args) == 1
    md = capsys.readouterr().out
    assert "4 executions" in md and "2 failed attempts in 2 failure clusters" in md
    for test, hint in hints.items():
        row, = [line for line in md.splitlines() if f"`{test}` |" in line]
        assert hint in row and "`v` (1/1)" in row

    # Use the same exports in advisory mode with an independently prepared plan.
    checks = ["--strict-order", "--details", "--expect", str(plan), "--commit", "v", "-f", "json"]
    assert main([str(reports[0]), *checks]) == 3
    partial = json.loads(capsys.readouterr().out)
    assert partial["expectations"]["counts"] == {"pass": 2, "fail": 0, "skip": 0, "missing": 2}
    assert not partial["flaky_tests"] and not partial["details"]["supporting_runs"]
    assert main([*map(str, reversed(reports)), *checks]) == 0
    full = json.loads(capsys.readouterr().out)
    assert full.pop("expectations")["complete"]
    detail = full.pop("details")
    assert full == report
    assert detail["planned_defaults"]["counts"] == {"any": 4, "commit": 4, "variant": 0}
    assert [(r["test"], r["run_id"], r["clusters"]) for r in detail["supporting_runs"]] == [
        ("probe::test_lock", "b", {"C1": 1}), ("probe::test_wait", "b", {"C2": 1}),
    ]
