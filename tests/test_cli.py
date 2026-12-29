import json
import subprocess
import sys
from pathlib import Path

import pytest

from flake_miner.__main__ import main


def run_json(capsys, *args, status=0):
    assert main(["--format", "json", *map(str, args)]) == status
    capture = capsys.readouterr()
    assert not capture.err
    return json.loads(capture.out)


def test_module_entry_point_runs_without_site_packages():
    proc = subprocess.run([sys.executable, "-B", "-S", "-m", "flake_miner", "fixtures"],
                          timeout=5, capture_output=True, text=True, check=True)
    assert not proc.stderr
    assert "3 flaky candidates" in proc.stdout
    assert "Index::visible[large]" in proc.stdout
    assert "Suspected causes are hypotheses" in proc.stdout
    assert "Missing commit" in proc.stdout
    assert "timeouterror: index not ready after <num>s" in proc.stdout
    assert str(Path.cwd()) not in proc.stdout
    assert proc.stdout == Path("examples/report.md").read_text(encoding="utf-8")


def test_reports_and_optional_gate(tmp_path, capsys):
    output = tmp_path / "report.json"
    assert main(["fixtures", "-f", "json", "-o", str(output), "--fail-on-flaky"]) == 1
    assert capsys.readouterr().out == ""
    full = run_json(capsys, "fixtures")
    assert json.loads(output.read_text(encoding="utf-8")) == full
    assert output.read_bytes() == Path("examples/report.json").read_bytes()
    assert run_json(capsys, "fixtures", "fixtures/01-baseline.xml") == full
    assert run_json(capsys, *sorted(Path("fixtures").iterdir(), reverse=True)) == full
    assert "report.json" not in output.read_text(encoding="utf-8")


def test_directory_discovery_and_fallback_revisions(tmp_path, capsys):
    nested = tmp_path / "job"
    nested.mkdir()
    failure = nested / "one.XML"
    failure.write_text('<testsuite><testcase name="t"><failure/></testcase></testsuite>')
    success = tmp_path / "two.xml"
    success.write_text('<testsuite><testcase name="t"/></testsuite>')
    (tmp_path / "notes.txt").write_text("not an input")
    assert not run_json(capsys, tmp_path, "--fail-on-flaky")["flaky_tests"]
    report = run_json(capsys, tmp_path, "--commit", "v1", "--fail-on-flaky", status=1)
    assert report["flaky_tests"][0]["flips"] == [{"commit": "v1", "passed": 1, "failed": 1}]
    separate = run_json(capsys, "--commit", "v1", nested, "--commit", "v2", success)
    assert not separate["flaky_tests"]
    assert separate["summary"]["missing_commit"] == 0


def test_empty_history_and_all_skips(tmp_path, capsys):
    path = tmp_path / "empty.json"
    path.write_text("[]")
    assert main(["--fail-on-flaky", str(path)]) == 0
    out = capsys.readouterr().out
    assert "No same-commit flips" in out and "No failed attempts" in out
    path.write_text('[{"test":"x", "status":"skipped"}]')
    report = run_json(capsys, path)
    assert report["summary"]["skipped"] == report["summary"]["tests"] == 1
    assert report["summary"]["missing_commit"] == 0
    assert not report["flaky_tests"] and not report["clusters"]


def test_literal_markdown_cells_and_unicode_json(tmp_path, capsys):
    path = tmp_path / "history.json"
    test = "check|`x`<b>\nΔ"
    path.write_text(json.dumps([
        {"test": test, "commit": "a|b", "status": "pass"},
        {"test": test, "commit": "a|b", "status": "fail", "message": "bad|`<tag>"},
    ]))
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "&#124;" in out and "&#96;" in out and "&lt;b&gt;" in out
    assert "<tag>" not in out and "\nΔ" not in out
    assert run_json(capsys, path)["flaky_tests"][0]["test"] == test


def test_errors_are_actionable_and_do_not_write_partial_output(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    old = tmp_path / "previous.md"
    old.write_text("keep")
    cases = [
        (["fixtures", bad, "-o", old], "bad.json"),
        ([bad, "-o", bad], "overwrite"),
        ([old], ".xml or .json"),
        ([tmp_path / "missing"], "not found"),
        (["--commit", "1", "--commit", "2", "fixtures"], "one per input"),
        (["--commit", "1", "fixtures", "--commit", "2", "fixtures"], "conflicting"),
        (["fixtures", "-o", tmp_path], "directory"),
    ]
    for args, detail in cases:
        with pytest.raises(SystemExit) as exc:
            main(list(map(str, args)))
        assert exc.value.code == 2
        capture = capsys.readouterr()
        assert not capture.out and detail in capture.err and "Traceback" not in capture.err
    assert old.read_text() == "keep"
    assert bad.read_text() == "{"


def assert_error(capsys, args, *details):
    with pytest.raises(SystemExit) as exc:
        main(list(map(str, args)))
    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert captured.out == "" and "Traceback" not in captured.err
    for text in details:
        assert text in captured.err
    return captured.err


def reject_history(tmp_path, capsys, args, *details, fmt="json"):
    """Check both output paths, with a saved report outside the input tree."""
    directory = tmp_path / "saved"
    directory.mkdir(exist_ok=True)
    target = directory / "report"
    target.write_bytes(b"keep")
    command = [*args, "--fail-on-flaky", "-f", fmt]
    err = assert_error(capsys, command, *details)
    assert_error(capsys, [*command, "-o", target], *details)
    assert target.read_bytes() == b"keep"
    assert list(directory.iterdir()) == [target]
    return err


def test_incomplete_scan_never_produces_a_verdict(tmp_path, capsys, monkeypatch):
    import os

    root = tmp_path / "runs"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "a.xml").write_text('<testsuite commit="v"><testcase name="T"/></testsuite>')
    (nested / "b.xml").write_text(
        '<testsuite commit="v"><testcase name="T"><failure/></testcase></testsuite>'
    )
    scan = os.scandir

    def unreadable(path):
        if Path(path) == nested:
            raise PermissionError("access denied")
        return scan(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", unreadable)
        reject_history(tmp_path, capsys, [root], "nested", "access denied")
    report = run_json(capsys, root, "--fail-on-flaky", status=1)
    assert report["summary"]["executions"] == 2
    assert report["flaky_tests"][0]["flips"] == [{"commit": "v", "passed": 1, "failed": 1}]


@pytest.mark.parametrize("fault", ["iteration", "stat"])
def test_scan_checks_every_entry(tmp_path, capsys, monkeypatch, fault):
    import os
    from contextlib import contextmanager

    root = tmp_path / "runs"
    root.mkdir()
    (root / "ok.json").write_text("[]")
    scan = os.scandir

    class Vanished:
        name = "missing.xml"
        path = str(root / name)

        def stat(self, *, follow_symlinks):
            assert not follow_symlinks
            raise FileNotFoundError("entry disappeared")

    def entries(real):
        yield from real
        if fault == "iteration":
            raise OSError("interrupted listing")
        yield Vanished()

    @contextmanager
    def interrupted(path):
        with scan(path) as real:
            yield entries(real) if Path(path) == root else real

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", interrupted)
        details = ("runs", "interrupted listing") if fault == "iteration" else ("missing.xml", "disappeared")
        reject_history(tmp_path, capsys, [root], *details)


def test_discovery_skips_symbolic_links_and_reports_empty_tree(tmp_path, capsys):
    root = tmp_path / "runs"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    bad = other / "bad.json"
    bad.write_text("{")
    (root / "directory").symlink_to(other, target_is_directory=True)
    (root / "file.json").symlink_to(bad)
    (root / "cycle").symlink_to(root, target_is_directory=True)
    reject_history(tmp_path, capsys, [root], "no XML or JSON")
    (root / "valid.JSON").write_text("[]")
    assert run_json(capsys, root)["summary"]["executions"] == 0


@pytest.mark.parametrize("fmt", ["md", "json"])
def test_invalid_unicode_cannot_damage_a_report(tmp_path, capsys, fmt):
    source = tmp_path / "invalid.json"
    source.write_text(r'[{"test":"T","status":"fail","message":"\ud800"}]')
    err = reject_history(tmp_path, capsys, [source], "invalid.json", "result 1", "message", "UTF-8", fmt=fmt)
    assert "d800" not in err
    source.write_text(json.dumps([{"test": "T", "status": "fail", "message": "Δ 🛠"}]))
    output = tmp_path / "saved" / "report"
    assert main([str(source), "-f", fmt, "-o", str(output)]) == 0
    assert "δ 🛠" in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("fault", ["write", "short write", "close", "replace"])
def test_failed_output_keeps_previous_state(tmp_path, capsys, monkeypatch, fault, exists):
    import os
    import tempfile
    from contextlib import contextmanager

    output = tmp_path / "result.md"
    if exists:
        output.write_bytes(b"keep")
    create = tempfile.NamedTemporaryFile

    @contextmanager
    def failing_file(*args, **kwargs):
        with create(*args, **kwargs) as tmp:
            assert Path(tmp.name).parent == tmp_path
            if fault in ("write", "short write"):
                write = tmp.write

                def partial(data):
                    count = write(data[:2])
                    if fault == "write":
                        raise OSError("write failed")
                    return count

                tmp.write = partial
            yield tmp
        if fault == "close":
            raise OSError("close failed")

    def failing_replace(src, dst):
        assert Path(src).read_bytes() == Path("examples/report.md").read_bytes()
        raise OSError("replace failed")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", failing_file)
    if fault == "replace":
        monkeypatch.setattr(os, "replace", failing_replace)
    assert_error(capsys, ["fixtures", "--fail-on-flaky", "-o", output], fault)
    assert list(tmp_path.iterdir()) == ([output] if exists else [])
    if exists:
        assert output.read_bytes() == b"keep"


def test_output_link_and_special_file_policy(tmp_path, capsys):
    import os

    source = tmp_path / "history.json"
    source.write_text("[]")
    hard = tmp_path / "hard"
    hard.hardlink_to(source)
    assert_error(capsys, [source, "-o", hard], "overwrite")
    assert source.read_text() == "[]"
    other = tmp_path / "other"
    link = tmp_path / "link"
    link.symlink_to(other)
    assert_error(capsys, [source, "-o", link], "symlink")
    assert not other.exists()
    other.write_bytes(b"keep")
    assert_error(capsys, [source, "-o", link], "symlink")
    assert link.is_symlink() and other.read_bytes() == b"keep"
    if hasattr(os, "mkfifo"):
        pipe = tmp_path / "pipe"
        os.mkfifo(pipe)
        assert_error(capsys, [source, "-o", pipe], "regular file")


@pytest.mark.parametrize("ext", ["xml", "json"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("second", ["unknown", " B ", "A"])
def test_commit_alias_permutations_at_the_gate(tmp_path, capsys, ext, reverse, second):
    fields = [("git.commit", "B"), ("git_commit", second)]
    if reverse:
        fields.reverse()
    path = tmp_path / f"sample.{ext}"
    if ext == "xml":
        attrs = " ".join(f'{key}="{val}"' for key, val in fields)
        path.write_text(f'<testsuite><testcase name="T" run_id="1" {attrs}><failure/></testcase>'
                        '<testcase name="T" run_id="2" commit="A"/></testsuite>')
    else:
        path.write_text(json.dumps([
            {"test": "T", "status": "fail", "run_id": "1", **dict(fields)},
            {"test": "T", "status": "pass", "run_id": "2", "commit": "A"},
        ]))
    if second == "A":
        reject_history(tmp_path, capsys, [path, "--commit", "A"], path.name, "commit", "git.commit", "git_commit")
    else:
        report = run_json(capsys, path, "--commit", "A", "--fail-on-flaky")
        assert report["summary"]["missing_commit"] == 0
        assert report["summary"]["executions"] == 2
        assert not report["flaky_tests"]


@pytest.mark.parametrize("body, issue", [
    ('{"tests":[],"tests":[]}', "duplicate"),
    ('[{"test":"T","status":"fail","status":"pass"}]', "duplicate"),
    ('{"runs":[{"tests":[],"sha":"A","sha":"B"}]}', "duplicate"),
    ('{"tests":[],"run_id":"A","run":"B"}', "run_id"),
    ('{"tests":[],"Attempt":0,"attempt":1}', "attempt"),
])
def test_invalid_json_fields_at_any_level(tmp_path, capsys, body, issue):
    path = tmp_path / "bad.json"
    path.write_text(body)
    reject_history(tmp_path, capsys, [path], path.name, issue)


@pytest.mark.parametrize("name, body, problem", [
    ("mixed.json", '{"runs":[],"tests":[{"test":"T","status":"fail"},{"test":"T","status":"pass"}]}', "exactly one"),
    ("mixed.json", '{"tests":[],"runs":[]}', "exactly one"),
    ("nested.json", '{"runs":[{"tests":[]},{"tests":[],"runs":[]}]}', "run 2"),
    ("missing.json", '{"runs":[{"runs":[]}]}', "run 1"),
    ("skip.xml", ('<testsuite commit="v"><testcase name="T" run="r1"><skipped/><rerunError/>'
                 '</testcase><testcase name="T" run="r2"/></testsuite>'), "skipped"),
    ("pass.xml", '<testsuite><testcase name="T" status="passed"><failure/></testcase></testsuite>', "pass"),
    ("props.xml", ('<testsuite><properties><property name="sha" value="A"/><property name="sha" value="B"/>'
                  '</properties></testsuite>'), "commit"),
])
def test_contradictions_produce_no_report(tmp_path, capsys, name, body, problem):
    path = tmp_path / name
    path.write_text(body)
    reject_history(tmp_path, capsys, [path], name, problem)


@pytest.mark.parametrize("history", [[], {"tests": []}, {"runs": []}, {"runs": [{"tests": []}]}])
def test_valid_empty_envelopes(tmp_path, capsys, history):
    path = tmp_path / "empty.json"
    path.write_text(json.dumps(history))
    report = run_json(capsys, path, "--fail-on-flaky")
    assert report["summary"]["tests"] == report["summary"]["executions"] == 0


def test_conflict_does_not_print_raw_diagnostics(tmp_path, capsys):
    source = tmp_path / "attempts.json"
    source.write_text(json.dumps([
        {"test": "T", "status": "fail", "attempt": 1, "run": "job", "message": f"expected 1 got {v}"}
        for v in [2, 9]
    ]))
    err = reject_history(tmp_path, capsys, [source], "T", "job", "attempt 1", "conflicting")
    assert "expected 1" not in err


def test_four_distinct_clusters_in_both_formats(tmp_path, capsys):
    source = tmp_path / "messages.json"
    messages = ["HTTP/1.1 404", "HTTP/1.1 503", "Traceback\nException: timeout", "Traceback\nException: deadlock"]
    source.write_text(json.dumps([
        {"test": str(i), "status": "fail", "message": msg} for i, msg in enumerate(messages)
    ]))
    report = run_json(capsys, source, "--fail-on-flaky")
    assert report["summary"]["failed_attempts"] == report["summary"]["clusters"] == 4
    assert main([str(source)]) == 0
    md = capsys.readouterr().out
    assert "4 failed attempts in 4 failure clusters" in md
    for cluster in report["clusters"]:
        assert f"| {cluster['id']} | 1 | `{cluster['signature']}`" in md
        assert cluster["suspected_cause"] in md


def test_coverage_and_sibling_warning_in_cli_examples(capsys):
    fixtures = run_json(capsys, "fixtures")
    assert fixtures["comparison"] == {"active_tests": 6, "comparable_tests": 5, "mixed_tests": 2}
    assert not fixtures["warnings"]
    assert main(["fixtures"]) == 0
    assert "5 of 6" in capsys.readouterr().out
    assert main(["examples/triage.xml", "--fail-on-flaky"]) == 1
    md = capsys.readouterr().out
    assert "Ambiguous XML" in md and "Timing (C2)" in md
    assert md == Path("examples/triage.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("body, issue", [
    ('[{"test":"T","test_id":"U","status":"pass"}]', "test_id"),
    ('[{"test":"T","status":"pass","outcome":"fail"}]', "outcome"),
    ('{"tests":[],"extra":NaN}', "number"),
])
def test_reject_other_contradictions_and_invalid_json(tmp_path, capsys, body, issue):
    path = tmp_path / "bad.json"
    path.write_text(body)
    reject_history(tmp_path, capsys, [path], path.name, issue)


def test_late_read_error_names_file_and_invalidates_all_results(tmp_path, capsys, monkeypatch):
    root = tmp_path / "inputs"
    root.mkdir()
    (root / "a.json").write_text('[{"test":"T","status":"pass"}]')
    broken = root / "b.json"
    broken.write_text("[]")
    read = Path.read_text

    def fail_read(path, *args, **kwargs):
        if path == broken:
            raise OSError("interrupted read")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_read)
    reject_history(tmp_path, capsys, [root], "b.json", "interrupted read")


def test_encoding_failure_after_render_does_not_open_destination(tmp_path, capsys, monkeypatch):
    from flake_miner import __main__ as cli

    target = tmp_path / "report.md"
    target.write_bytes(b"keep")
    monkeypatch.setattr(cli, "markdown", lambda report: "\ud800")
    monkeypatch.setattr(cli, "_save", lambda *args: pytest.fail("writer started before encoding"))
    assert_error(capsys, ["fixtures", "--fail-on-flaky", "-o", target], "encode")
    assert target.read_bytes() == b"keep"
    assert list(tmp_path.iterdir()) == [target]


def test_report_requires_an_existing_parent(tmp_path, capsys):
    target = tmp_path / "missing" / "output.md"
    assert_error(capsys, ["fixtures", "-o", target], "cannot write", "output.md")
    assert not target.parent.exists()


@pytest.mark.parametrize("left, right", [(" A ", "A"), ("unknown", "-")])
def test_overlapping_default_spellings_are_canonical(tmp_path, capsys, left, right):
    source = tmp_path / "source.json"
    source.write_text('[{"test":"T","status":"pass"}]')
    report = run_json(capsys, tmp_path, "--commit", left, source, "--commit", right)
    assert report["summary"]["executions"] == 1
    assert report["summary"]["missing_commit"] == int(right == "-")


@pytest.mark.parametrize("reverse", [False, True])
def test_warning_exposes_order_sensitive_gate_and_repair(tmp_path, capsys, reverse):
    path = tmp_path / "combined.xml"
    suites = [
        '<testsuite name="one"><testcase classname="C" name="t"><error/></testcase></testsuite>',
        '<testsuite name="two"><testcase classname="C" name="t"/></testsuite>',
    ]
    if reverse:
        suites.reverse()
    body = "<testsuites>" + "".join(suites) + "</testsuites>"
    path.write_text(body)
    result = run_json(capsys, path, "--fail-on-flaky", status=int(not reverse))
    assert result["warnings"][0]["test"] == "C::t"
    assert result["summary"]["executions"] == 1
    path.write_text(body.replace('name="one"', 'run_id="one"').replace('name="two"', 'run_id="two"'))
    repaired = run_json(capsys, path, "--fail-on-flaky")
    assert not repaired["warnings"] and not repaired["flaky_tests"]
    assert repaired["summary"]["executions"] == 2


@pytest.mark.parametrize("fields, comparable, mixed, expected", [
    ([], 4, 4, ["Lease::renew", "Cache::ready", "Path::join", "Runtime::encode"]),
    (["os"], 4, 3, ["Lease::renew", "Cache::ready", "Runtime::encode"]),
    (["python"], 3, 3, ["Lease::renew", "Cache::ready", "Path::join"]),
    (["os", "python"], 3, 2, ["Lease::renew", "Cache::ready"]),
])
def test_matrix_controls(capsys, fields, comparable, mixed, expected):
    flags = [arg for key in fields for arg in ("--group-by", key)]
    result = run_json(capsys, "samples/matrix", *flags, "--fail-on-flaky", status=1)
    assert ("matrix" in result) == bool(fields)
    assert [row["test"] for row in result["flaky_tests"]] == expected
    assert result["comparison"] == {"active_tests": 4, "comparable_tests": comparable, "mixed_tests": mixed}
    assert result["summary"]["executions"] == 13
    assert result["summary"]["failed_attempts"] == sum(c["failed_attempts"] for c in result["clusters"]) == 8
    assert result["flaky_tests"][1]["suspected_cause"] == ("Timing" if "os" in fields else "Concurrency")
    if fields:
        assert result["matrix"]["pooled_mixed_tests"] == result["matrix"]["pooled_comparable_tests"] == 4


@pytest.mark.parametrize("fmt", ["json", "md"])
def test_matrix_examples_repeatable_with_reordered_paths_and_keys(tmp_path, capsys, fmt):
    expected = Path(f"examples/matrix.{fmt}").read_bytes()
    dest = tmp_path / "result"
    dest.write_text("previous")
    inputs = sorted(Path("samples/matrix").iterdir(), reverse=True)
    args = ["--group-by", "PYTHON", *map(str, inputs), "--group-by", "os", "-f", fmt, "-o", str(dest)]
    assert main([*args, "--fail-on-flaky"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and not captured.err
    assert dest.read_bytes() == expected


@pytest.mark.parametrize("fmt", ["json", "md"])
def test_same_id_across_variants_is_neither_a_retry_nor_a_flip(tmp_path, capsys, fmt):
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps({"commit": "v", "run_id": "one", "tests": [
        {"test": "T", "os": "a", "status": "fail"},
        {"test": "T", "os": "b", "status": "pass"},
    ]}))
    old = run_json(capsys, path, "--fail-on-flaky", status=1)
    assert old["summary"]["executions"] == old["flaky_tests"][0]["retry_passes"] == 1
    assert main([str(path), "--group-by", "os", "--fail-on-flaky", "-f", fmt]) == 0
    out = capsys.readouterr().out
    if fmt == "json":
        grouped = json.loads(out)
        assert grouped["summary"]["executions"] == 2 and not grouped["flaky_tests"]
        assert grouped["matrix"]["disagreements"] == [{
            "test": "T", "commit": "v", "within_variant": False, "variants": [
                {"variant": {"os": "a"}, "passed": 0, "failed": 1},
                {"variant": {"os": "b"}, "passed": 1, "failed": 0},
            ],
        }]
    else:
        assert "No flips within a variant" in out and "only across variants" in out
        assert "| `T` | `v` | 0 | `os=a` 0/1 · `os=b` 1/0 |" in out


def test_path_labels_fallback_and_overlap(tmp_path, capsys):
    root = tmp_path / "first"
    root.mkdir()
    a = root / "a.xml"
    b = tmp_path / "b.json"
    a.write_text('<testsuite><testcase name="T"><failure/></testcase></testsuite>')
    b.write_text('[{"test":"T","status":"pass"}]')
    gate = ["--commit", "v", "--fail-on-flaky"]
    split = run_json(capsys, "--variant", "a", root, "--variant", "b", b, *gate)
    assert split["matrix"]["group_by"] == ["variant"] and not split["flaky_tests"]
    common = run_json(capsys, root, b, "--variant", "a", *gate, status=1)
    assert common["flaky_tests"][0]["score"] == 1
    assert split == run_json(capsys, b, a, root, "--variant", "b", "--variant", "a", "--variant", " a ", *gate)
    reject_history(tmp_path, capsys, [root, a, "--variant", "a", "--variant", "b"], "conflicting variant")
    b.write_text('[{"test":"T","variant":"a","status":"pass"}]')
    overridden = run_json(capsys, root, b, "--variant", "a", "--variant", "b", *gate, status=1)
    assert overridden == common


@pytest.mark.parametrize("options, detail", [
    (["--group-by", "Git.SHA"], "reserved"),
    (["--group-by", "run-id"], "reserved"),
    (["--group-by", "status"], "reserved"),
    (["--group-by", "test"], "reserved"),
    (["--group-by", "os,python"], "invalid"),
    (["--group-by", "Job.OS", "--group-by", "job-os"], "duplicate"),
    (["--variant", "unknown"], "label"),
    (["--variant", "a", "--variant", "b"], "one per input"),
    (["--variant", "a", "--group-by", "os"], "--group-by"),
])
def test_invalid_group_options_are_errors_even_on_empty_history(tmp_path, capsys, options, detail):
    empty = tmp_path / "none.json"
    empty.write_text("[]")
    reject_history(tmp_path, capsys, [empty, *options], detail)


@pytest.mark.parametrize("group", [("--group-by", "os"), ("--variant", "linux")])
def test_empty_matrix_reports_policy_without_claiming_coverage(tmp_path, capsys, group):
    source = tmp_path / "empty.xml"
    source.write_text("<testsuite/>")
    assert main([str(source), *group]) == 0
    md = capsys.readouterr().out
    assert "Grouped by" in md and "No non-skipped" in md
    matrix = run_json(capsys, source, *group)["matrix"]
    assert matrix["group_by"] == (["os"] if group[0] == "--group-by" else ["variant"])
    assert matrix["pooled_mixed_tests"] == matrix["pooled_comparable_tests"] == 0


@pytest.mark.parametrize("filename, contents, info", [
    ("missing.json", '{"runs":[{"tests":[{"test":"T","status":"skip"}]}]}', "run 1: result 1: T"),
    ("missing.xml", '<testsuite><testcase name="T" os="n/A"/></testsuite>', "missing grouping field"),
    ("invalid.json", '[{"test":"T","status":"fail","os":true}]', "result 1"),
    ("conflict.xml", '<testsuite os="x" OS="y"><testcase name="T"/></testsuite>', "conflicting"),
])
def test_invalid_labels_invalidate_the_entire_scan(tmp_path, capsys, filename, contents, info):
    path = tmp_path / filename
    path.write_text(contents)
    reject_history(tmp_path, capsys, ["samples/matrix", path, "--group-by", "os"], filename, info, "os")


def test_variant_labels_are_literal_and_unselected_properties_stay_private(tmp_path, capsys):
    label = "x|`bad`<tag>\nΔ"
    path = tmp_path / "a.json"
    path.write_text(json.dumps([
        {"test": "T", "os": label, "commit": "v", "status": s, "unselected": "do-not-emit"}
        for s in ["fail", "pass"]
    ]))
    result = run_json(capsys, path, "--group-by", "os")
    assert result["matrix"]["disagreements"][0]["variants"][0]["variant"] == {"os": label}
    assert main([str(path), "--group-by", "os"]) == 0
    md = capsys.readouterr().out
    assert "os=x&#124;&#96;bad&#96;&lt;tag&gt;&#92;nΔ" in md
    assert "do-not-emit" not in md + repr(result)


@pytest.mark.parametrize("body, detail", [
    ("<details><failure/></details>", "failure"),
    ('<testcase name="X"><failure/></testcase>', "testcase"),
    ("<m:flakyError/>", "namespace"),
    ('<properties><property name="commit" value="v">w</property></properties><failure/>', "conflicting commit"),
    ({"tests": [{"test": "T", "run": "b", "commit": "v", "status": "fail"}]}, "tests"),
    ({"runs": None}, "runs"),
    ({"classname": "C", "name": "U"}, "conflicting"),
])
def test_bad_result_preempts_plan_and_other_candidate(tmp_path, capsys, body, detail):
    plan = tmp_path / "plan.json"
    plan.write_text('{"comparisons":[{"test":"T","commit":"v","runs":["a","b"]}]}')
    if isinstance(body, str):
        source = tmp_path / "case.xml"
        source.write_text('<testsuite xmlns:m="urn:metrics" commit="v"><testcase name="T" run="a"/>'
                          f'<testcase name="T" run="b">{body}</testcase></testsuite>')
    else:
        source = tmp_path / "case.json"
        row = {"test": "T", "run": "a", "commit": "v", "status": "pass"}
        source.write_text(json.dumps([row, row | {"run": "b"} | body]))
    for paths in ([source, "fixtures"], ["fixtures", source]):
        for fmt in ("md", "json"):
            reject_history(tmp_path, capsys, [*paths, "--strict-order", "--expect", plan],
                           source.name, detail, fmt=fmt)


def test_component_collision_before_plan_lookup(tmp_path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text('{"comparisons":[{"test":"A::B::f","commit":"v","runs":["a","b"]}]}')
    a, b = tmp_path / "a.xml", tmp_path / "b.xml"
    a.write_text('<testsuite commit="v"><testcase classname="A::B" name="f" run="a"/></testsuite>')
    b.write_text('<testsuite commit="v"><testcase classname="A" name="B::f" run="b"><failure/></testcase></testsuite>')
    for paths in ([a, b], [b, a]):
        for fmt in ("md", "json"):
            reject_history(tmp_path, capsys, [*paths, "--expect", plan],
                           "A::B::f", "components", fmt=fmt)


@pytest.mark.parametrize("fields", [{}, {"message": None}, {"message": ""}, {"message": " \t "}])
def test_fallback_conflicts_protect_existing_reports(tmp_path, capsys, fields):
    first = {"test": "T", "status": "fail", "attempt": 1, "run": "b", "error": "timeout", **fields}
    other = first | {"error": "deadlock"}
    path = tmp_path / "history.json"
    for pair in ([first, other], [other, first]):
        path.write_text(json.dumps([*pair, {"test": "T", "status": "pass", "attempt": 2, "run": "b"}]))
        for fmt in ("md", "json"):
            err = reject_history(tmp_path, capsys, [path], "b", "conflicting", "attempt 1", fmt=fmt)
            assert "timeout" not in err and "deadlock" not in err


@pytest.mark.parametrize("fmt", ["md", "json"])
def test_trailing_diagnostic_text_cannot_hide_a_conflicting_attempt(tmp_path, capsys, fmt):
    source = tmp_path / "case.xml"
    source.write_text("""<testsuite commit="v" run="a">
        <testcase name="T" attempt="1"><failure><system-out/>timeout 1</failure></testcase>
        <testcase name="T" attempt="1"><failure><system-out/>timeout 2</failure></testcase>
        <testcase name="T" attempt="2"/>
    </testsuite>""")
    err = reject_history(tmp_path, capsys, [source, "--strict-order"], "conflicting", "attempt 1", fmt=fmt)
    assert "timeout" not in err


def test_container_shaped_like_failure_cannot_hide_behind_a_complete_plan(tmp_path, capsys):
    source = tmp_path / "case.json"
    plan = tmp_path / "plan.json"
    plan.write_text('{"comparisons":[{"test":"T","commit":"v","runs":["a","b"]}]}')
    source.write_text(json.dumps({
        "test": "T", "outcome": "fail", "run": "b", "commit": "v",
        "tests": [{"test": "T", "run": run, "status": "pass"} for run in ["a", "b"]],
    }))
    for fmt in ("md", "json"):
        reject_history(tmp_path, capsys, [source, "--expect", plan], "case.json", "container", fmt=fmt)
