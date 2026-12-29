from pathlib import Path

import pytest

from flake_miner.analysis import analyze
from flake_miner.inputs import read_report


def result(status, test="T", **fields):
    return {"test": test, "status": status, **fields}


def test_fixture_evidence_and_totals_independent_of_file_order():
    files = sorted(Path("fixtures").iterdir())
    report = analyze(row for f in files for row in read_report(f))
    assert analyze(row for f in reversed(files) for row in read_report(f)) == report
    assert report["summary"] == {
        "tests": 7, "executions": 16, "passed": 9, "failed": 6, "skipped": 1,
        "failed_attempts": 10, "missing_commit": 1, "flaky_tests": 3, "clusters": 4,
    }
    top, retry, flip = report["flaky_tests"]
    assert (top["test"], top["score"], top["rank"]) == ("Index::visible[large]", 3, 1)
    assert top["flips"] == [
        {"commit": "cafe001", "passed": 1, "failed": 1},
        {"commit": "cafe002", "passed": 1, "failed": 1},
    ]
    assert top["recoveries"] == [{"commit": "cafe002", "run_id": "build-04", "failed_attempts": 1}]
    assert top["failed_attempts"] == 3 and top["failed"] == 2
    assert top["clusters"] == {"C1": 3}
    assert retry["retry_passes"] == 2 and not retry["flips"]
    assert flip["retry_passes"] == 0 and len(flip["flips"]) == 1
    assert report["clusters"][0]["tests"] == {"Index::visible[large]": 3, "Search::suggest": 1}
    assert sum(c["failed_attempts"] for c in report["clusters"]) == 10
    assert [t["test"] for t in report["other_failures"]] == ["Index::size", "Token::expiry"]


@pytest.mark.parametrize("commits", [(None, None), ("unknown", "unknown"), ("r1", "r2"), ("r1", "")])
def test_cannot_combine_missing_or_different_revisions(load, commits):
    report = analyze(load([result("pass", commit=commits[0]), result("fail", commit=commits[1])]))
    assert not report["flaky_tests"]
    assert len(report["other_failures"]) == 1
    assert len(report["clusters"]) == 1


def test_no_cross_test_or_cross_run_recovery(load):
    report = analyze(load([
        result("fail", "one", run_id="r"),
        result("pass", "one", run_id="s"),
        result("pass", "two", run_id="r"),
        result("fail", "three", run_id="r", commit="v1"),
        result("pass", "three", run_id="r", commit="v2"),
        result("pass", "four", run_id="r", attempt=2),
    ]))
    assert not report["flaky_tests"]
    assert report["summary"]["executions"] == 6


def test_run_zero_is_an_explicit_run_even_without_attempt_numbers(load):
    report = analyze(load([result("fail", run_id=0), result("pass", run_id=0)]))
    assert report["flaky_tests"][0]["recoveries"] == [
        {"commit": None, "run_id": "0", "failed_attempts": 1}
    ]


def test_missing_ids_cannot_join_independent_rows(load):
    rows = [result("fail", run_id="unknown"), result("pass", run_id="unknown")]
    assert not analyze(load(rows))["flaky_tests"]


def test_repeated_disagreement_counts_one_point_per_commit(load):
    rows = [result(s, commit="same") for s in ("pass", "skip", "fail", "error", "passed")]
    report = analyze(load(rows))
    flagged, = report["flaky_tests"]
    assert flagged["score"] == 1
    assert flagged["flips"] == [{"commit": "same", "passed": 2, "failed": 2}]
    assert flagged["skipped"] == 1
    assert flagged["retry_passes"] == 0


def test_implicit_run_scope_is_local_to_a_report(load):
    a = load('<testsuite><testcase name="test"><error/></testcase></testsuite>')
    b = load('<testsuite><testcase name="test"/></testsuite>')
    assert not analyze(a + b)["flaky_tests"]
    same = load("""<testsuite>
        <testcase name="test"><failure/></testcase>
        <testcase name="test"><skipped/></testcase>
        <testcase name="test"/>
    </testsuite>""")
    assert analyze(same)["flaky_tests"][0]["retry_passes"] == 1


@pytest.mark.parametrize("run_id", ["job", 0])
def test_numbered_retries_sorted_and_deduplicated_across_reports(load, run_id):
    earlier = load([result("fail", run_id=run_id, attempt=1, message="timeout")])
    later = load([result("pass", run_id=run_id, attempt=3),
                  result("fail", run_id=run_id, attempt=2, message="timeout")])
    report = analyze(later + earlier + earlier)
    flagged, = report["flaky_tests"]
    assert flagged["score"] == 1 and flagged["failed_attempts"] == 2
    assert flagged["recoveries"] == [{"commit": None, "run_id": str(run_id), "failed_attempts": 2}]
    assert report["summary"]["passed"] == 1


def test_skips_cannot_create_a_recovery_or_hide_a_failure(load):
    report = analyze(load({"tests": [
        result("fail"), result("skip"), result("skip", "only skip"),
    ]}))
    assert not report["flaky_tests"]
    assert report["summary"]["failed"] == report["summary"]["skipped"] == 1
    assert report["summary"]["missing_commit"] == 1


def test_last_real_attempt_must_pass(load):
    report = analyze(load({"tests": [result("pass"), result("fail"), result("error")]}))
    assert not report["flaky_tests"]
    assert report["summary"]["failed_attempts"] == 2


def test_reject_ambiguous_retry_order(load):
    with pytest.raises(ValueError, match="spans reports"):
        analyze(load([result("fail", run_id="r")]) + load([result("pass", run_id="r")]))
    with pytest.raises(ValueError, match="conflicting"):
        analyze(load({"tests": [result("fail", attempt=1), result("pass", attempt=1)]}))
    with pytest.raises(ValueError, match="mix"):
        analyze(load({"tests": [result("fail"), result("pass", attempt=2)]}))


def test_ties_break_by_mixed_commits_then_test_id(load):
    rows = [result("fail", "A", run_id="r"), result("pass", "A", run_id="r")]
    for name in ("C", "B"):
        rows.extend([result("pass", name, commit="v"), result("fail", name, commit="v")])
    report = analyze(load(rows))
    assert [(r["rank"], r["test"], r["score"]) for r in report["flaky_tests"]] == [
        (1, "B", 1), (2, "C", 1), (3, "A", 1),
    ]


def test_top_cause_uses_local_frequency_not_global_cluster_size(load):
    rows = [result("fail", message="timeout"), result("fail", message="timeout"),
            result("fail", message="deadlock"), result("pass")]
    rows += [result("fail", "other", message="deadlock")] * 4
    report = analyze(load(rows, "v"))
    assert report["clusters"][0]["suspected_cause"] == "Concurrency"
    assert report["flaky_tests"][0]["suspected_cause"] == "Timing"
    assert report["flaky_tests"][0]["clusters"] == {"C2": 2, "C1": 1}


@pytest.mark.parametrize("formats", ["json-json", "xml-xml", "xml-json"])
@pytest.mark.parametrize("recover", [True, False])
def test_numbered_records_compare_diagnostics_before_masking(load, formats, recover):
    def observation(fmt, number):
        if fmt == "json":
            return load([result("fail", run="r", attempt=1, message=f"expected 1 got {number}")])
        return load(f'<testsuite run="r"><testcase name="T" attempt="1">'
                    f'<failure>expected 1 got {number}</failure></testcase></testsuite>')

    first, second = formats.split("-")
    a, b = observation(first, 2), observation(second, 9)
    end = load([result("pass", run="r", attempt=2)]) if recover else []
    for rows in (a + b + end, end + b + a):
        with pytest.raises(ValueError, match="conflicting.*attempt 1"):
            analyze(rows)
    identical = analyze(a + observation(second, 2) + end)
    assert identical["summary"]["failed_attempts"] == 1
    assert identical["summary"]["flaky_tests"] == int(recover)


@pytest.mark.parametrize("diff", [
    {"type": "ERROR"}, {"message": "boom 2"}, {"message": "BOOM 1"}, {"message": "boom 1\nextra"},
])
def test_duplicate_comparison_is_case_and_line_sensitive(load, diff):
    first = result("fail", attempt=0, run_id="r", type="Error", message="boom 1")
    with pytest.raises(ValueError, match="conflicting"):
        analyze(load([first, first | diff]))


def test_recovered_xml_records_compare_all_diagnostics_in_order(load):
    def recovered(first, second):
        return load(f'<testsuite run_id="r"><testcase name="T" attempt="1">'
                    f'<flakyFailure>{first}</flakyFailure><flakyError><stackTrace>{second}</stackTrace>'
                    '</flakyError></testcase></testsuite>')

    original = recovered(1, 2)
    assert analyze(original + recovered(1, 2))["summary"]["failed_attempts"] == 2
    for different in (recovered(1, 3), recovered(2, 1)):
        with pytest.raises(ValueError, match="conflicting"):
            analyze(original + different)


def test_distinct_attempts_with_same_signature_cluster_without_raw_text(load):
    from flake_miner.markdown import markdown

    rows = load({"run": "r", "tests": [
        result("fail", attempt=1, message="expected 1 got 2"),
        result("fail", attempt=2, message="expected 1 got 9"),
        result("pass", attempt=3),
    ]})
    report = analyze(rows)
    candidate, = report["flaky_tests"]
    assert candidate["retry_passes"] == 1 and candidate["failed_attempts"] == 2
    assert candidate["clusters"] == {"C1": 2}
    assert report["clusters"][0]["signature"] == "expected <num> got <num>"
    assert "expected 1" not in repr(rows) + repr(report) + markdown(report)


@pytest.mark.parametrize("reverse", [False, True])
def test_unlabeled_cross_suite_group_warns_in_both_orders(load, reverse):
    from flake_miner.markdown import markdown

    suites = [
        '<testsuite name="one"><testcase classname="C" name="t"><error/></testcase></testsuite>',
        '<testsuite name="two"><testcase classname="C" name="t"/></testsuite>',
    ]
    if reverse:
        suites.reverse()
    report = analyze(load("<testsuites>" + "".join(suites) + "</testsuites>"))
    warning, = report["warnings"]
    assert warning["test"] == "C::t" and warning["commit"] is None and warning["cases"] == 2
    assert warning["code"] == "ambiguous_xml_run"
    assert "run ID" in warning["message"]
    assert "Ambiguous XML" in markdown(report) and "`C::t`" in markdown(report)
    assert report["summary"]["flaky_tests"] == int(not reverse)


@pytest.mark.parametrize("left, right", [
    ('run_id="a"', 'run_id="b"'), ('run_id="a"', 'run_id="a"'), ('attempt="1"', 'attempt="2"'),
])
def test_explicit_retry_boundaries_do_not_warn(load, left, right):
    rows = load(f"""<testsuites><testsuite><testcase name="T" {left}><error/></testcase></testsuite>
                    <testsuite><testcase name="T" {right}/></testsuite></testsuites>""")
    assert not analyze(rows)["warnings"]


def test_warn_only_for_implicit_xml_across_distinct_suite_elements(load):
    rows = load("""<testsuite name="outer">
        <testcase name="T"><error/></testcase>
        <testcase name="T"/>
        <testcase name="Another"><flakyFailure/></testcase>
        <testsuite name="same"><testcase name="X"/></testsuite>
        <testsuite name="same"><testcase name="X"/></testsuite>
    </testsuite>""")
    json_run = load({"tests": [result("fail"), result("pass")]})
    report = analyze(rows + json_run)
    assert [w["test"] for w in report["warnings"]] == ["outer::same::X"]
    assert report["summary"]["flaky_tests"] == 3


def test_only_failures_that_support_the_ranking_choose_the_cause():
    report = analyze(read_report(Path("examples/triage.xml")))
    ledger, delivery = report["flaky_tests"]
    assert ledger["test"] == "Ledger::post" and ledger["score"] == 1
    assert ledger["suspected_cause"] == "Timing" and ledger["failed_attempts"] == 3
    assert ledger["flips"] == [{"commit": "B", "passed": 1, "failed": 1}]
    assert report["clusters"][0]["suspected_cause"] == "Concurrency"
    assert ledger["clusters"]["C1"] == 2
    assert ledger["evidence_clusters"] == {ledger["cause_cluster"]: 1}
    assert ledger["cause_cluster"] != "C1"
    assert delivery["suspected_cause"] == "Network or service"
    assert report["warnings"][0]["test"] == delivery["test"]
    assert report["comparison"] == {"active_tests": 3, "comparable_tests": 1, "mixed_tests": 1}


def test_recovery_on_mixed_revision_contributes_once_and_ties_break_by_signature(load):
    report = analyze(load([
        result("fail", commit="x", run="job", message="timeout"),
        result("pass", commit="x", run="job"),
        result("error", commit="x", run="second", message="deadlock"),
        result("error", message="assert"), result("error", message="assert"),
    ]))
    row, = report["flaky_tests"]
    assert row["score"] == 2 and row["failed_attempts"] == 4
    assert row["suspected_cause"] == "Concurrency"
    assert row["evidence_clusters"] == {"C2": 1, "C3": 1}
    assert row["cause_cluster"] == "C2"


@pytest.mark.parametrize("rows, expected", [
    ([], (0, 0, 0)),
    ([result("skip", commit="a"), result("skip", commit="a")], (0, 0, 0)),
    ([result("fail", run="r"), result("pass", run="r")], (1, 0, 0)),
    ([result("pass", commit="a"), result("skip", commit="a")], (1, 0, 0)),
    ([result("fail", commit="a"), result("pass", commit="b")], (1, 0, 0)),
    ([result("pass", commit="a"), result("pass", commit="a")], (1, 1, 0)),
    ([result("fail", commit="a"), result("pass", commit="a")], (1, 1, 1)),
])
def test_coverage_counts_distinct_tests_and_final_outcomes(load, rows, expected):
    coverage = analyze(load(rows))["comparison"]
    assert (coverage["active_tests"], coverage["comparable_tests"], coverage["mixed_tests"]) == expected


def test_evidence_and_inventory_reconcile_and_ignore_file_order():
    from flake_miner.markdown import markdown

    paths = [*sorted(Path("fixtures").iterdir()), Path("examples/triage.xml")]
    reports = [read_report(path) for path in paths]
    for group in (reports[:-1], reports[-1:], reports):
        report = analyze(row for records in group for row in records)
        reverse = analyze(row for records in reversed(group) for row in records)
        assert report == reverse and markdown(report) == markdown(reverse)
        s = report["summary"]
        assert sum(s[k] for k in ("passed", "failed", "skipped")) == s["executions"]
        assert sum(c["failed_attempts"] for c in report["clusters"]) == s["failed_attempts"]
        assert sum(t["failed_attempts"] for t in report["flaky_tests"] + report["other_failures"]) == s["failed_attempts"]
        for cluster in report["clusters"]:
            assert sum(cluster["tests"].values()) == cluster["failed_attempts"]
        for row in report["flaky_tests"]:
            assert sum(row["clusters"].values()) == row["failed_attempts"]
            assert row["score"] == len(row["flips"]) + len(row["recoveries"])
            assert row["cause_cluster"] in row["evidence_clusters"]
            for cluster, count in row["evidence_clusters"].items():
                assert 0 < count <= row["clusters"][cluster]


@pytest.mark.parametrize("first", [
    '<testsuite><testcase classname="A::B" name="f"/></testsuite>',
    '<testsuite name="A"><testsuite name="B"><testcase name="f"/></testsuite></testsuite>',
    [{"classname": "A::B", "name": "f", "status": "pass"}],
])
def test_colliding_boundaries_survive_intervening_opaque_id_and_order(load, first):
    a = load(first)
    middle = load([result("pass", "A::B::f")])
    b = load('<testsuite><testcase classname="A" name="B::f"><failure/></testcase></testsuite>')
    for records in (a + middle + b, b + middle + a):
        with pytest.raises(ValueError, match="conflicting.*components") as exc:
            analyze(records)
        assert str(("A", "B::f")) in str(exc.value)
        assert str(("A::B", "f") if isinstance(first, list) or "classname" in first
                   else ("A", "B", "f")) in str(exc.value)


@pytest.mark.parametrize("fields", [{}, {"message": None}, {"message": ""}, {"message": " \n "}])
def test_fallback_diagnostic_compared_before_masking_and_across_formats(load, fields):
    first = result("fail", run="r", attempt=1, error="timeout 1", **fields)
    xml = load('<testsuite run="r"><testcase name="T" attempt="1"><failure>timeout 1</failure>'
               '</testcase></testsuite>')
    pass_row = result("pass", run="r", attempt=3)
    for other in (first | {"error": "timeout 2"}, first | {"error": "deadlock"}):
        for bad in ([first, other], [other, first]):
            with pytest.raises(ValueError, match="conflicting.*attempt 1"):
                analyze(load([*bad, pass_row]))
    assert analyze(load([first, first]) + xml)["summary"]["failed_attempts"] == 1
    second = first | {"attempt": 2, "error": "timeout 2"}
    report = analyze(xml + load([first, second, pass_row]))
    candidate, = report["flaky_tests"]
    assert candidate["score"] == candidate["retry_passes"] == 1
    assert candidate["evidence_clusters"] == {"C1": 2}
    assert report["clusters"][0]["signature"] == "timeout <num>"
    assert load([first | {"message": "deadlock"}])[0].failures == ("deadlock",)
