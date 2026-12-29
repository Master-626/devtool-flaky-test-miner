"""Variant boundaries at the reader, execution, scoring and presentation layers."""

import json
from itertools import product

import pytest

from flake_miner.analysis import analyze
from flake_miner.inputs import Result
from flake_miner.markdown import markdown


def observation(os, status, commit="v", **extra):
    return {"test": "T", "os": os, "status": status, "commit": commit, **extra}


def test_matching_fields_across_formats_and_layers(load):
    xml = load("""<testsuites xmlns="urn:junit" commit="v" OS="inherited" job.arch="32">
      <testsuite os="linux">
        <properties><property name="os">overridden</property></properties>
        <testcase name="T" job-arch="unknown">
          <properties><property name="JOB_ARCH" value="0"/></properties>
          <error>timeout</error>
        </testcase>
      </testsuite>
    </testsuites>""", group_by=("OS", "job.arch"))
    rows = load({"commit": "v", "JOB_ARCH": "32", "os": "inherited", "runs": [
        {"os": " linux ", "Job.Arch": 0, "tests": [
            {"test": "T", "status": "pass", "OS": None, "job-arch": " 0 ", "job_arch": 0}
        ]}
    ]}, group_by=("job-arch", "os"))
    assert xml[0].variant == rows[0].variant == (("job_arch", "0"), ("os", "linux"))
    report = analyze(xml + rows)
    assert report["matrix"]["group_by"] == ["job_arch", "os"]
    assert report["flaky_tests"][0]["score"] == 1


@pytest.mark.parametrize("value", [False, 3.11, [], {}, "\ud800"])
def test_only_selected_metadata_is_consumed_and_validated(load, value):
    data = {"OS": value, "tests": [observation("linux", "pass")]}
    assert load(data)[0].variant == ()
    with pytest.raises(ValueError, match="history.json: OS"):
        load(data, group_by=("os",))


@pytest.mark.parametrize("reverse", [True, False])
def test_alias_validation_precedes_an_override(load, reverse):
    labels = [("Job.OS", "x"), ("job-os", "y")]
    if reverse:
        labels.reverse()
    options = {"group_by": ("job_os",)}
    props = "".join(f'<property name="{k}">{v}</property>' for k, v in labels)
    with pytest.raises(ValueError, match="report.xml: testsuite .*conflicting job_os"):
        load(f'<testsuite job_os="z"><properties>{props}</properties></testsuite>', **options)
    with pytest.raises(ValueError, match="history.json: run 1: conflicting job_os"):
        load({"runs": [{**dict(labels), "tests": []}]}, **options)


def test_variant_tuple_is_exact_and_cannot_collide_at_separators(load):
    data = [
        observation("a,b", "pass", db="c"),
        observation("a", "fail", db="b,c"),
        observation("A,B", "fail", db="c"),
    ]
    result = analyze(load(data, group_by=("db", "os")))
    assert result["comparison"]["comparable_tests"] == 0
    assert not result["flaky_tests"]
    split, = result["matrix"]["disagreements"]
    assert len(split["variants"]) == 3 and not split["within_variant"]


def test_reused_attempt_numbers_are_local_to_each_variant(load):
    def read(*rows):
        return load([observation(os, outcome, run=0, attempt=attempt, message=msg)
                     for os, outcome, attempt, msg in rows], group_by=("os",))

    first = read(("linux", "fail", 0, "timeout"), ("windows", "pass", 0, ""))
    last = read(("windows", "fail", 1, "deadlock"), ("linux", "pass", 1, ""))
    report = analyze(last + first + first)
    assert report == analyze(first + last)
    assert report["summary"]["executions"] == report["summary"]["failed_attempts"] == 2
    row, = report["flaky_tests"]
    assert row["score"] == 1 and row["flips"] == []
    assert row["recoveries"] == [
        {"commit": "v", "run_id": "0", "variant": {"os": "linux"}, "failed_attempts": 1}
    ]
    assert row["suspected_cause"] == "Timing" and sum(row["evidence_clusters"].values()) == 1
    assert not report["matrix"]["disagreements"][0]["within_variant"]
    with pytest.raises(ValueError, match="os='linux'.*conflicting results for attempt 0"):
        analyze(first + read(("linux", "fail", 0, "timeout 2")))


def test_group_before_validating_cross_file_attempt_order(load):
    def run(os, status):
        return load([observation(os, status, run_id="job")], group_by=("os",))

    failed = run("linux", "fail")
    assert not analyze(failed + run("windows", "pass"))["flaky_tests"]
    with pytest.raises(ValueError, match="supply attempt numbers"):
        analyze(failed + run("linux", "pass"))


def test_interleaved_anonymous_cases_use_variant_specific_order(load):
    rows = load({"tests": [
        observation("linux", "fail"), observation("windows", "pass"),
        observation("linux", "skip"), observation("windows", "fail"),
        observation("linux", "pass"), observation("windows", "skip"),
    ]}, group_by=("os",))
    report = analyze(rows)
    candidate, = report["flaky_tests"]
    assert candidate["recoveries"][0]["variant"] == {"os": "linux"}
    assert (candidate["score"], candidate["passed"], candidate["failed"]) == (1, 1, 1)
    assert report["matrix"]["pooled_mixed_tests"] == 1
    assert report["comparison"]["comparable_tests"] == 0


def test_unknown_commits_still_allow_only_local_recovery_and_skips_do_not_mix(load):
    rows = load([
        observation("a", "fail", None, run=1), observation("b", "pass", None, run=1),
        observation("b", "fail", None, run=2), observation("b", "pass", None, run=2),
        observation("a", "skip"), observation("a", "pass"),
    ], group_by=("os",))
    report = analyze(rows)
    assert report["summary"]["missing_commit"] == 3
    assert report["summary"]["skipped"] == 1
    assert report["matrix"]["pooled_comparable_tests"] == 0
    assert not report["matrix"]["disagreements"]
    top, = report["flaky_tests"]
    assert top["score"] == top["retry_passes"] == 1
    assert top["recoveries"][0]["variant"] == {"os": "b"}


def test_multiple_mixed_variants_and_commits_score_by_commit(load):
    rows = [observation(os, status, rev, message="timeout")
            for os, rev, status in product(("a", "b"), ("A", "B"), ("pass", "fail"))]
    rows.extend([observation("c", "fail", "A", message="deadlock"),
                 observation("d", "pass", "C"), observation("e", "fail", "C", message="deadlock")])
    result = analyze(load(rows, group_by=("os",)))
    candidate, = result["flaky_tests"]
    assert candidate["score"] == 2
    assert candidate["flips"] == [{"commit": c, "passed": 2, "failed": 2} for c in "AB"]
    assert candidate["failed_attempts"] == 6 and candidate["evidence_clusters"] == {"C1": 4}
    assert result["matrix"]["pooled_mixed_tests"] == result["comparison"]["mixed_tests"] == 1
    details = result["matrix"]["disagreements"]
    assert [(d["commit"], d["within_variant"]) for d in details] == [("A", True), ("B", True), ("C", False)]


def test_xml_warnings_and_recovery_order_respect_variant_boundaries(load):
    def read(os):
        return load(f"""<testsuites commit="v">
          <testsuite os="{os}"><testcase name="T"><failure/></testcase></testsuite>
          <testsuite os="{os}"><testcase name="T"/></testsuite>
        </testsuites>""", group_by=("os",))

    a, b = read("a"), read("b")
    report = analyze(a + b)
    assert json.dumps(report) == json.dumps(analyze(b + a))
    assert [w["variant"]["os"] for w in report["warnings"]] == ["a", "b"]
    assert [r["variant"]["os"] for r in report["flaky_tests"][0]["recoveries"]] == ["a", "b"]
    assert "at `v` `os=a` (2 cases)" in markdown(report)
    split = load("""<testsuites commit="v">
        <testsuite os="a"><testcase name="T"><error/></testcase></testsuite>
        <testsuite os="b"><testcase name="T"/></testsuite>
    </testsuites>""", group_by=("os",))
    assert not analyze(split)["warnings"] and not analyze(split)["flaky_tests"]


def test_cannot_accidentally_mix_grouping_policies_in_library(load):
    data = [observation("linux", "pass", db="local")]
    by_os = load(data, group_by=("os",))
    for other in (load(data), load(data, group_by=("db",))):
        with pytest.raises(ValueError, match="inconsistent grouping"):
            analyze(by_os + other)


def test_overly_specific_labels_remove_all_comparisons_but_keep_retries(load):
    data = [
        observation("linux", "fail", run="first", worker=1),
        observation("linux", "pass", run="first", worker=1),
        observation("linux", "fail", run="second", worker=2),
    ]
    by_os = analyze(load(data, group_by=("os",)))
    by_worker = analyze(load(data, group_by=("os", "worker")))
    assert by_os["flaky_tests"][0]["score"] == 2
    assert by_worker["flaky_tests"][0]["score"] == 1
    assert by_worker["comparison"]["comparable_tests"] == 0
    assert by_worker["matrix"]["pooled_comparable_tests"] == 1
    assert "No repeats within a variant" in markdown(by_worker)
    assert "No repeats within a variant" not in markdown(by_os)


def test_all_two_job_pairs_against_independent_outcome_sets():
    """Two variants with two final outcomes each, including all skip placements."""
    for statuses in product(("pass", "fail", "skip"), repeat=4):
        rows = [
            Result("T", "v", str(i), None, status, ("bad",) if status == "fail" else (),
                   object(), variant=(("os", os),))
            for i, (os, status) in enumerate(zip("aabb", statuses))
        ]
        result = analyze(rows)
        active = [s for s in statuses if s != "skip"]
        groups = (statuses[:2], statuses[2:])
        mixed = sum(set(group) == {"pass", "fail"} for group in groups)
        assert result["comparison"] == {
            "active_tests": int(bool(active)),
            "comparable_tests": int(any("skip" not in group for group in groups)),
            "mixed_tests": int(bool(mixed)),
        }, statuses
        assert result["matrix"]["pooled_comparable_tests"] == int(len(active) >= 2)
        assert result["matrix"]["pooled_mixed_tests"] == int(len(set(active)) == 2)
        assert result["summary"]["failed_attempts"] == statuses.count("fail")
        assert bool(result["flaky_tests"]) == bool(mixed)
        if mixed:
            candidate, = result["flaky_tests"]
            assert candidate["score"] == 1
            assert candidate["flips"] == [{"commit": "v", "passed": mixed, "failed": mixed}]
            assert candidate["evidence_clusters"] == {"C1": mixed}
