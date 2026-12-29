"""The plan describes the intended repeats independently of observed scores."""

import json
from itertools import product
from pathlib import Path

import pytest

from flake_miner.__main__ import main
from flake_miner.analysis import analyze
from flake_miner.inputs import read_plan
from flake_miner.markdown import markdown

PAIR = {"test": "T", "commit": "v", "runs": ["a", "b"]}


def save_plan(tmp_path, *rows):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"comparisons": rows}), encoding="utf-8")
    return path


def result(run, status="pass", **extra):
    return {"test": "T", "commit": "v", "run_id": run, "status": status, **extra}


def check_error(capsys, tmp_path, args, detail):
    target = tmp_path / "prior.md"
    target.write_bytes(b"keep")
    with pytest.raises(SystemExit) as exc:
        main([*map(str, args), "--fail-on-flaky", "-o", str(target)])
    captured = capsys.readouterr()
    assert exc.value.code == 2 and not captured.out
    assert detail in captured.err and "Traceback" not in captured.err
    assert target.read_bytes() == b"keep"


@pytest.mark.parametrize("fmt", ["json", "md"])
def test_checked_matrix_is_reproducible_with_or_without_gate(fmt, tmp_path, capsys):
    expected = Path(f"examples/checked.{fmt}").read_text(encoding="utf-8")
    options = ["--expect", "plans/matrix.json", "--strict-order", "-f", fmt]
    status = main(["samples/matrix", "--group-by", "os", "--group-by", "python", *options])
    captured = capsys.readouterr()
    assert status == 3 and captured.out == expected and not captured.err
    target = tmp_path / "saved"
    target.write_text("old")
    files = sorted(Path("samples/matrix").iterdir(), reverse=True)
    reverse = json.loads(Path("plans/matrix.json").read_text())["comparisons"][::-1]
    for entry in reverse:
        entry["runs"].reverse()
    options[1] = str(save_plan(tmp_path, *reverse))
    assert main([*map(str, files), "--group-by", "python", "--group-by", "OS",
                 *options, "--fail-on-flaky", "-o", str(target)]) == 3
    assert target.read_bytes() == expected.encode()
    if fmt == "json":
        report = json.loads(expected)
        check = report.pop("expectations")
        assert report == json.loads(Path("examples/matrix.json").read_text(encoding="utf-8"))
        assert check["counts"] == {"pass": 3, "fail": 2, "skip": 1, "missing": 2}
        assert not check["complete"]
        assert [c["complete"] for c in check["comparisons"]] == [True, True, False, False]
    else:
        assert "5 of 8" in expected and "`job-b` skip, `job-d` missing" in expected


def test_every_pair_of_present_absent_and_skipped_runs(load, tmp_path):
    plan = read_plan(save_plan(tmp_path, PAIR))
    # Predict both outputs directly from the pair, independently of run reduction.
    states = ("pass", "fail", "skip", "missing")
    for a, b in product(states, repeat=2):
        pair = {"a": a, "b": b}
        records = [result(k, v) for k, v in pair.items() if v != "missing"]
        report = analyze(load(records), plan=plan)
        complete = {a, b} <= {"pass", "fail"}
        check = report["expectations"]
        assert check["complete"] is complete
        assert check["counts"] == {s: (a, b).count(s) for s in states}
        assert check["comparisons"] == [
            {"test": "T", "commit": "v", "variant": {}, "runs": pair, "complete": complete}
        ]
        assert bool(report["flaky_tests"]) == ({a, b} == {"pass", "fail"})
        assert report["summary"]["executions"] == len(records)
        md = markdown(report)
        assert f"`a` {a}, `b` {b}" in md
        assert ("Plan complete." in md) == complete


@pytest.mark.parametrize("replacement", [
    {"test": "U"}, {"commit": "other"}, {"commit": None}, {"os": "windows"},
    {"run_id": None}, {"run_id": "other"}, {"run_id": 17},
])
def test_one_substitution_preserves_volume_and_breaks_only_its_slot(load, tmp_path, replacement):
    pair = PAIR | {"variant": {"OS": "linux"}, "runs": ["a", "0017"]}
    plan = read_plan(save_plan(tmp_path, pair), "os")
    data = [result("a", os="linux"), result("0017", os="linux"), result("extra", os="linux")]

    def check(rows):
        report = analyze(load(rows, group_by=["os"]), plan=plan)
        assert report["summary"]["executions"] == 3
        # Extra observations make the test comparable even with one wrong ID.
        assert report["comparison"]["comparable_tests"] == 1
        return report["expectations"]

    assert check(data)["complete"]
    data[1].update(replacement)
    changed = check(data)
    assert not changed["complete"]
    assert changed["comparisons"][0]["runs"] == {"0017": "missing", "a": "pass"}


def test_duplicate_and_retry_attempts_cannot_substitute_for_an_independent_run(load, tmp_path):
    plan = read_plan(save_plan(tmp_path, PAIR))
    failure = load([result("a", "fail", attempt=0, message="Timeout")])
    retry = load([result("a", attempt=1), result("a", "skip", attempt=2)])
    one_job = retry + failure + failure
    report = analyze(one_job, plan=plan, strict_order=True)
    assert report["summary"]["executions"] == 1 and report["summary"]["failed_attempts"] == 1
    assert report["flaky_tests"][0]["score"] == 1
    assert report["expectations"]["comparisons"][0]["runs"] == {"a": "pass", "b": "missing"}
    second = load('<testsuite commit="v" run="b"><testcase name="T"><error/><rerunError/></testcase></testsuite>')
    repaired = analyze(one_job + second, plan=plan, strict_order=True)
    assert repaired["expectations"]["complete"]
    assert repaired["expectations"]["comparisons"][0]["runs"] == {"a": "pass", "b": "fail"}
    assert repaired["summary"]["failed_attempts"] == 3
    assert repaired["flaky_tests"][0]["score"] == 2


def test_independent_requirements_across_commits_and_variants(load, tmp_path):
    plan = read_plan(save_plan(tmp_path, *[
        PAIR | {"variant": {"job.os": os}, "commit": rev}
        for os, rev in product(("linux", "windows"), ("v1", "v2"))
    ]), "JOB-OS")
    records = [result(run, commit=rev, job_os=os) for os, rev, run in
               product(("linux", "windows"), ("v1", "v2"), ("a", "b"))]
    check = analyze(load(records[:-1], group_by="job_os"), plan=plan)["expectations"]
    assert check["counts"] == {"pass": 7, "fail": 0, "missing": 1, "skip": 0}
    incomplete, = [c for c in check["comparisons"] if not c["complete"]]
    assert incomplete["commit"] == "v2" and incomplete["variant"] == {"job_os": "windows"}
    assert incomplete["runs"] == {"a": "pass", "b": "missing"}


@pytest.mark.parametrize("gated", [True, False])
def test_missing_file_then_repair_and_an_unplanned_flip(tmp_path, capsys, gated):
    plan = save_plan(tmp_path, PAIR)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps([result("a")]))
    options = [str(tmp_path), "--expect", str(plan), "-f", "json"]
    if gated:
        options.append("--fail-on-flaky")

    def run(code):
        assert main(options) == code
        captured = capsys.readouterr()
        assert not captured.err
        return json.loads(captured.out)

    assert not run(3)["expectations"]["complete"]
    b.write_text(json.dumps([result("b")]))
    assert run(0)["expectations"]["complete"]
    b.write_text(json.dumps([result("b"), result("x", test="U"), result("y", "fail", test="U")]))
    report = run(int(gated))
    assert report["expectations"]["complete"]
    assert report["flaky_tests"][0]["test"] == "U"
    a.unlink()
    assert run(3)["summary"]["flaky_tests"] == 1


def test_defaults_and_literal_plan_fields(capsys, tmp_path):
    label, test = "a|`<tag>", "B|`run"
    plan = save_plan(tmp_path, PAIR | {"variant": {"Variant": label}, "runs": [0, "1"], "test": test})
    data = tmp_path / "source.json"
    data.write_text(json.dumps([{"test": test, "status": "passed", "run": k} for k in ("0", 1)]))
    flags = [str(data), "--variant", label, "--commit", "v", "--expect", str(plan)]
    assert main(flags) == 0
    md = capsys.readouterr().out
    assert "Plan complete" in md and "&#124;" in md and "&#96;" in md and "<tag>" not in md
    assert main([*flags, "-f", "json"]) == 0
    check = json.loads(capsys.readouterr().out)["expectations"]
    assert check["comparisons"][0]["runs"] == {"0": "pass", "1": "pass"}


@pytest.mark.parametrize("data, detail", [
    ([], "object"), ({"comparisons": [], "extra": True}, "only comparisons"),
    ({"comparisons": []}, "nonempty"), ({"comparisons": "a"}, "array"),
    ({"comparisons": [None]}, "comparison 1"),
    ({"comparisons": [PAIR, PAIR | {"commit": " v "}]}, "duplicate comparison"),
    ('{"comparisons":[],"comparisons":[]}', "duplicate JSON key"),
    ('{"comparisons":NaN}', "number"), ("{", "plan.json"),
])
def test_invalid_plan_is_an_error_even_with_candidates(tmp_path, capsys, data, detail):
    plan = tmp_path / "plan.json"
    plan.write_text(data if isinstance(data, str) else json.dumps(data))
    check_error(capsys, tmp_path, ["fixtures", "--expect", plan], detail)


@pytest.mark.parametrize("updates, detail", [
    ({"commit": "unknown"}, "commit"), ({"test": " "}, "test"), ({"extra": 1}, "expected test"),
    ({"runs": "ab"}, "array"), ({"runs": ["a"]}, "two"), ({"runs": ["a", " a "]}, "duplicate"),
    ({"runs": [0, "0"]}, "duplicate"), ({"runs": [True, "a"]}, "integer"),
    ({"runs": ["a", None]}, "missing"), ({"runs": ["a", "n/a"]}, "missing"),
    ({"variant": {"os": "linux"}}, "variant keys"), ({"variant": []}, "variant keys"),
    ({"test": "\ud800"}, "UTF-8"),
])
def test_bad_comparison_identifies_entry(tmp_path, updates, detail):
    with pytest.raises(ValueError, match=f"plan.json: comparison 2: .*{detail}"):
        read_plan(save_plan(tmp_path, PAIR, PAIR | updates))


@pytest.mark.parametrize("variant", [None, {}, {"python": "3"}, {"os": "-"}, {"os": "x", "OS": "x"}])
def test_plan_cannot_drop_or_duplicate_a_grouping_field(tmp_path, capsys, variant):
    plan = save_plan(tmp_path, PAIR | {"variant": variant})
    check_error(capsys, tmp_path, ["samples/matrix", "--group-by", "os", "--expect", plan], "comparison 1")


def test_plan_is_protected_and_does_not_count_as_a_history(tmp_path, capsys):
    directory = tmp_path / "inputs"
    directory.mkdir()
    plan = save_plan(directory, PAIR)
    original = plan.read_bytes()
    check_error(capsys, tmp_path, [directory, "--expect", plan], "no reports")
    check_error(capsys, tmp_path, [plan, "--expect", plan], "cannot also")
    check_error(capsys, tmp_path, ["fixtures", "--expect", directory], "regular")
    alias = tmp_path / "copy"
    alias.hardlink_to(plan)
    for name in [alias, plan]:
        with pytest.raises(SystemExit) as exc:
            main(["fixtures", "--expect", str(plan), "-o", str(name)])
        assert exc.value.code == 2 and "overwrite" in capsys.readouterr().err
        assert name.read_bytes() == original


@pytest.mark.parametrize("reverse", [False, True])
def test_strict_order_rejects_both_suite_orders_before_replacement(tmp_path, capsys, reverse):
    suites = ['<testsuite><testcase name="T"><error/></testcase></testsuite>',
              '<testsuite><testcase name="T"/></testsuite>']
    path = tmp_path / "combined.xml"
    if reverse:
        suites.reverse()
    path.write_text("<testsuites>" + "".join(suites) + "</testsuites>")
    assert main([str(path), "--fail-on-flaky"]) == int(not reverse)
    assert "Ambiguous XML" in capsys.readouterr().out
    plan = save_plan(tmp_path, PAIR)
    check_error(capsys, tmp_path, [path, "--strict-order", "--expect", plan], "attempt numbers")


@pytest.mark.parametrize("fmt", ["xml", "json"])
def test_strict_order_distinguishes_retry_from_independent_repeats(load, fmt):
    def pair(a, b):
        if fmt == "xml":
            def case(fields, body):
                attrs = " ".join(f'{key}="{value}"' for key, value in fields.items())
                return f'<testcase name="T" {attrs}>{body}</testcase>'
            return load('<testsuite commit="v">' + case(a, "<error/>") + case(b, "") + "</testsuite>")
        return load({"commit": "v", "tests": [
            {"test": "T", "status": "fail", **a}, {"test": "T", "status": "pass", **b}
        ]})

    for label in ({}, {"run_id": "same"}):
        for order in (1, -1):
            with pytest.raises(ValueError, match="distinct run IDs"):
                analyze(pair(label, label)[::order], strict_order=True)
    by_number = pair({"attempt": 0}, {"attempt": 1})
    by_job = pair({"run": "a"}, {"run": "b"})
    for rows, retries in ((by_number, 1), (by_job, 0)):
        candidate, = analyze(rows[::-1], strict_order=True)["flaky_tests"]
        assert candidate["score"] == 1 and candidate["retry_passes"] == retries
        assert len(candidate["flips"]) == 1 - retries


def test_strict_order_ignores_skips_and_considers_variants_first(load):
    data = [result("a", state, os=os) for state, os in
            [("pass", "x"), ("skip", "x"), ("fail", "y"), ("fail", "y")]]
    report = analyze(load(data, group_by="os"), strict_order=True)
    assert not report["flaky_tests"] and report["summary"]["failed_attempts"] == 2
    with pytest.raises(ValueError, match="attempt numbers"):
        analyze(load(data), strict_order=True)


def test_two_plans_cannot_silently_override_each_other(tmp_path, capsys):
    plan = save_plan(tmp_path, PAIR)
    check_error(capsys, tmp_path, ["fixtures", "--expect", plan, "--expect", plan], "one --expect")


@pytest.mark.parametrize("fmt", ["md", "json"])
def test_different_jobs_can_produce_identical_aggregate_reports(capsys, fmt):
    def compare(second, checked, code):
        args = ["samples/replay/first.xml", f"samples/replay/{second}.json",
                "--strict-order", "--fail-on-flaky", "-f", fmt]
        if checked:
            args.extend(["--expect", "plans/replay.json"])
        assert main(args) == code
        captured = capsys.readouterr()
        assert not captured.err
        return captured.out

    assert compare("expected", False, 0) == compare("substitute", False, 0)
    complete = compare("expected", True, 0)
    gap = compare("substitute", True, 3)
    if fmt == "md":
        assert "`0017` pass" in complete and "`0017` missing" in gap
    else:
        full = json.loads(complete)
        incomplete = json.loads(gap)
        assert full.pop("expectations")["complete"]
        assert incomplete.pop("expectations")["comparisons"][0]["runs"]["0017"] == "missing"
        assert full == incomplete
        assert full["summary"]["passed"] == 2


@pytest.mark.parametrize("prop, exit_code", [
    ("", 1), ('<property name="commit">w</property>', 3),
    ('<property name="commit" value="">w</property>', 3),
    ('<property name="commit" value="-">w</property>', 3),
])
def test_property_values_determine_plan_and_gate(tmp_path, capsys, prop, exit_code):
    source = tmp_path / "case.xml"
    source.write_text('<testsuite commit="v"><testcase name="T" run="a"/><testcase name="T" run="b">'
                      f'<properties>{prop}</properties><failure/></testcase></testsuite>')
    args = [str(source), "--strict-order", "-f", "json"]
    plan = ["--expect", str(save_plan(tmp_path, PAIR))]
    for extra in ([], plan):
        for gate in ([], ["--fail-on-flaky"]):
            status = main([*args, *extra, *gate])
            report = json.loads(capsys.readouterr().out)
            assert status == (3 if extra and prop else int(bool(gate) and not prop))
            assert report["summary"]["failed_attempts"] == 1
            assert report["comparison"]["mixed_tests"] == int(not prop)
            if extra:
                assert report["expectations"]["complete"] == (exit_code == 1)
                assert report["expectations"]["counts"]["missing"] == int(bool(prop))


@pytest.mark.parametrize("second, status", [
    ({"classname": "C", "name": "U"}, 3),
    ({"name": "T", "test_id": "T"}, 0),
    ({"test": "T", "status": "fail"}, 1),
])
def test_plan_uses_unambiguous_identity_across_formats(tmp_path, capsys, second, status):
    a, b = tmp_path / "a.xml", tmp_path / "b.json"
    a.write_text('<testsuite commit="v"><testcase name="T" run="a"/></testsuite>')
    b.write_text(json.dumps([{"commit": "v", "run": "b", "status": "pass"} | second]))
    args = ["--strict-order", "--expect", str(save_plan(tmp_path, PAIR)), "--fail-on-flaky", "-f", "json"]
    for paths in ((a, b), (b, a)):
        assert main([*map(str, paths), *args]) == status
        check = json.loads(capsys.readouterr().out)["expectations"]
        assert check["complete"] == (status != 3)
        assert check["comparisons"][0]["runs"]["b"] == {3: "missing", 0: "pass", 1: "fail"}[status]


def test_job_ids_distinguish_spaces_controls_and_literal_escapes(tmp_path, capsys):
    from html import unescape

    strange = "job|\x01\t\r`\u2028Δ"
    ids = ["job 7", "job\n7", r"job\n7", strange]
    source = tmp_path / "cases.json"
    source.write_text(json.dumps([result(ids[0]), result(ids[2], "fail"), result(strange, "skip")]))
    args = [str(source), "--expect", str(save_plan(tmp_path, PAIR | {"runs": ids})), "--fail-on-flaky"]
    assert main([*args, "-f", "json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["expectations"]["comparisons"][0]["runs"] == dict(zip(ids, ("pass", "missing", "fail", "skip")))
    assert main(args) == 3
    md = capsys.readouterr().out
    table = md.split("## Planned comparisons")[1].split("## Ranked candidates")[0]
    row, = [line for line in table.splitlines() if line.startswith("| `T`")]
    assert row.count("|") == 6 and "&#124;" in row and "&#96;" in row
    text = unescape(row)
    assert "`job 7` pass" in text
    assert r"<code>job\n7</code> missing" in text
    assert r"<code>job\\n7</code> fail" in text
    assert r"<code>job|\x01\t\r`\u2028Δ</code> skip" in text


def test_variant_and_recovery_labels_see_the_same_escapes(load):
    from html import unescape

    history = [result("job\n1", "fail", os="x\ny", attempt=1),
               result("job\n1", os="x\ny", attempt=2), result("b", "fail", os="x y")]
    report = analyze(load(history, group_by=["os"]))
    text = unescape(markdown(report))
    assert r"<code>job\n1</code> @ `v` <code>os=x\ny</code>" in text
    assert r"<code>os=x\ny</code> 1/0" in text
    assert "`os=x y` 0/1" in text
