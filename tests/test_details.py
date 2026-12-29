"""The extra trace must reconcile to the default report without changing a decision."""

import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from flake_miner.__main__ import main
from flake_miner.analysis import analyze
from flake_miner.inputs import read_plan, read_report
from flake_miner.markdown import markdown


def reconcile(report):
    counts = defaultdict(Counter)
    for run in report["details"]["supporting_runs"]:
        counts[run["test"]].update(run["clusters"])
    assert dict(counts) == {r["test"]: r["evidence_clusters"] for r in report["flaky_tests"]}


@pytest.mark.parametrize("fmt", ["json", "md"])
def test_audit_example_explains_both_the_labels_and_the_hint(fmt, capsys):
    opts = ["--commit", "demo-3", "--variant", "linux", "--strict-order", "--expect", "plans/audit.json", "-f", fmt]
    assert main(["samples/audit", *opts, "--details", "--fail-on-flaky"]) == 1
    capture = capsys.readouterr()
    assert not capture.err
    assert "job-a" in capture.out and "job-b" in capture.out
    assert capture.out.encode() == Path(f"examples/audit.{fmt}").read_bytes()
    paths = sorted(Path("samples/audit").iterdir(), reverse=True)
    assert main([*map(str, paths), *opts, "--details"]) == 0
    assert capsys.readouterr().out == capture.out
    assert main(["samples/audit", *opts, "--fail-on-flaky"]) == 1
    base = capsys.readouterr().out
    if fmt == "json":
        report = json.loads(capture.out)
        reconcile(report)
        detail = report.pop("details")
        assert report == json.loads(base)
        assert report["flaky_tests"][0]["score"] == 2
        assert report["flaky_tests"][0]["suspected_cause"] == "Timing"
        assert [(r["run_id"], r["basis"], r["clusters"]) for r in detail["supporting_runs"]] == [
            ("job-a", "mixed_failure", {"C2": 1}), ("job-b", "mixed_failure", {"C1": 1}),
            ("job-c", "retry_pass", {"C2": 1}),
        ]
        defaults = detail["planned_defaults"]
        assert defaults["counts"] == {"any": 2, "commit": 1, "variant": 1}
        assert [(x["run_id"], x["fields"]) for x in defaults["slots"]] == [
            ("job-a", ["commit"]), ("job-b", ["variant"]),
        ]
    else:
        assert "Supporting failures by run" in capture.out and "Supporting failures by run" not in base
        assert "`job-c` | Retry pass | C2 × 1" in capture.out
        assert "`job-d`" not in capture.out


@pytest.mark.parametrize("embedded", [True, False])
def test_default_count_is_per_planned_active_slot(load, embedded):
    plan = {("T", "v", (("variant", "os"),)): ("a", "b", "skipped", "absent")}
    tags = {"commit": "v", "variant": "os"} if embedded else {}
    rows = [{"test": "T", "run": run, "status": "skip" if run == "skipped" else "pass", **tags}
            for run in ("a", "b", "skipped", "other")]
    report = analyze(load(rows, "v", variant="os"), details=True, plan=plan)
    n = 0 if embedded else 2
    defaults = report["details"]["planned_defaults"]
    assert defaults["counts"] == {"any": n, "commit": n, "variant": n}
    assert len(defaults["slots"]) == n
    assert report["expectations"]["counts"] == {"pass": 2, "fail": 0, "skip": 1, "missing": 1}
    assert report["details"]["supporting_runs"] == []
    assert not report["flaky_tests"]


def test_default_origin_survives_mixed_attempts_and_equal_duplicates(load):
    plan = {("T", "v", (("variant", "os"),)): ("a", "b")}
    tagged = {"commit": "v", "variant": "os"}
    failed = {"test": "T", "run": "a", "attempt": 1, "status": "fail", "error": "timeout 781"}
    passed = {"test": "T", "attempt": 2, "status": "pass", **tagged}
    rows = [failed | {"commit": "unknown", "variant": "os"}, failed | tagged,
            passed | {"run": "a", "variant": "-"}, passed | {"run": "b"},
            {"test": "T", "run": "b", "attempt": 1, "status": "skip"}]
    results = load(rows, "v", variant="os")
    report = analyze(results, plan=plan, details=True)
    assert report == analyze(reversed(results), plan=plan, details=True)
    assert report["details"]["planned_defaults"]["slots"] == [
        {"test": "T", "commit": "v", "variant": {"variant": "os"}, "run_id": "a",
         "fields": ["commit", "variant"]}]
    assert report["summary"]["failed_attempts"] == 1
    assert "781" not in json.dumps(report) + markdown(report)
    reconcile(report)


def test_swapping_diagnostics_preserves_totals_but_changes_the_log_to_open(load):
    def inspect(left, right):
        rows = [{"test": "T", "commit": "v", "run": run, "status": "fail" if message else "pass",
                 "message": message} for run, message in [("a", left), ("b", right), ("c", "")]]
        return analyze(load(rows), details=True, plan={("T", "v", ()): ("a", "b", "c")})

    a, b = inspect("timeout", "deadlock"), inspect("deadlock", "timeout")
    assert markdown(a) != markdown(b)
    for report, ids in [(a, ["C2", "C1"]), (b, ["C1", "C2"])]:
        reconcile(report)
        runs = report.pop("details")["supporting_runs"]
        assert [(r["run_id"], r["clusters"]) for r in runs] == [("a", {ids[0]: 1}), ("b", {ids[1]: 1})]
    assert a == b


def test_anonymous_runs_group_by_context_without_inventing_ids(load):
    data = [{"test": "T", "status": s, "commit": "v"} for s in ["fail", "fail", "pass"]]
    data += [{"test": "T", "status": "fail", "commit": "other"}]
    recovered = load('<testsuite><testcase name="T"><flakyError/></testcase></testsuite>')
    report = analyze(load(data) + recovered, details=True)
    assert "planned_defaults" not in report["details"]
    assert report["details"]["supporting_runs"] == [
        {"test": "T", "commit": None, "variant": {}, "run_id": None, "basis": "retry_pass", "clusters": {"C1": 1}},
        {"test": "T", "commit": "v", "variant": {}, "run_id": None, "basis": "mixed_failure", "clusters": {"C1": 2}},
    ]
    assert "unattributed" in markdown(report)
    reconcile(report)


@pytest.mark.parametrize("folder", ["fixtures", "samples/matrix"])
def test_trace_reconciles_each_candidate_with_or_without_matrix(folder):
    fields = ("os", "python") if folder == "samples/matrix" else ()
    plan = read_plan(Path("plans/matrix.json"), fields) if fields else None
    rows = [r for f in Path(folder).iterdir() for r in read_report(f, group_by=fields)]
    report = analyze(rows, plan=plan, details=True)
    reconcile(report)
    assert report == analyze(reversed(rows), plan=plan, details=True)
    details = report.pop("details")
    assert report == analyze(rows, plan=plan)
    if fields:
        assert details["planned_defaults"]["slots"] == []
        assert all(job["variant"]["os"] == "linux" for job in details["supporting_runs"])


@pytest.mark.parametrize("commit, variant, missing, support, score, hint", [
    ("demo-3", "linux", set(), {"C2": 2, "C1": 1}, 2, "Timing"),
    ("demo-3", "windows", {"job-b"}, {"C2": 2}, 2, "Timing"),
    ("-", "linux", {"job-a"}, {"C1": 1, "C2": 1}, 2, "Concurrency"),
    ("-", "windows", {"job-a", "job-b"}, {"C2": 1}, 1, "Timing"),
])
def test_audit_sensitivity_at_constant_volume(capsys, commit, variant, missing, support, score, hint):
    args = ["samples/audit", "--commit", commit, "--variant", variant, "--expect", "plans/audit.json",
            "--strict-order", "--fail-on-flaky", "--details"]
    assert main([*args, "-f", "json"]) == (3 if missing else 1)
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["executions"] == report["summary"]["failed_attempts"] == 4
    check, = report["expectations"]["comparisons"]
    assert {name for name, outcome in check["runs"].items() if outcome == "missing"} == missing
    assert report["details"]["planned_defaults"]["counts"] == {
        "any": 2 - len(missing), "commit": int("job-a" not in missing), "variant": int("job-b" not in missing),
    }
    row, = report["flaky_tests"]
    assert row["score"] == score and row["suspected_cause"] == hint
    assert row["clusters"] == {"C1": 2, "C2": 2} and row["evidence_clusters"] == support
    reconcile(report)
    assert main(args) == (3 if missing else 1)
    assert capsys.readouterr().out == markdown(report)


def test_reused_run_ids_keep_separate_support_across_variants_and_revisions(load):
    # The same two run IDs are reused in all four contexts. At v both variants
    # flip, while at w only the recovered execution supplies evidence.
    rows = []
    for rev, os, first, second in [
        ("v", "a", "timeout", ""), ("v", "b", "", "deadlock"),
        ("w", "a", "unrelated", "unrelated"), ("w", "b", "timeout", ""),
    ]:
        for job, message in (("x", first), ("y", second)):
            rows.append({"test": "T", "run": job, "os": os, "commit": rev, "attempt": 1,
                         "status": "fail" if message else "pass", "message": message})
    rows.append({"test": "T", "run": "x", "os": "b", "commit": "w", "attempt": 2, "status": "pass"})
    records = load(rows, group_by="os")
    report = analyze(records, details=True, strict_order=True)
    assert report == analyze(reversed(records), details=True, strict_order=True)
    candidate, = report["flaky_tests"]
    assert candidate["score"] == 2 and candidate["failed_attempts"] == 5
    assert candidate["flips"] == [{"commit": "v", "passed": 2, "failed": 2}]
    signatures = {c["id"]: c["signature"] for c in report["clusters"]}
    support = report["details"]["supporting_runs"]
    assert [(r["commit"], r["variant"]["os"], r["run_id"], r["basis"],
             {signatures[k]: n for k, n in r["clusters"].items()}) for r in support] == [
        ("v", "a", "x", "mixed_failure", {"timeout": 1}),
        ("v", "b", "y", "mixed_failure", {"deadlock": 1}),
        ("w", "b", "x", "retry_pass", {"timeout": 1}),
    ]
    reconcile(report)
