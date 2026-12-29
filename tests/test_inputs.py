from pathlib import Path

import pytest

from flake_miner.inputs import read_report


def test_namespaces_nested_suites_and_property_precedence(load):
    rows = load("""
        <testsuites xmlns="urn:demo" commit="root" run_id="1">
          <testsuite name="api">
            <properties><property name="GIT_COMMIT">suite</property></properties>
            <testsuite name="fast">
              <testcase name="get[0]"/>
              <testcase classname="Request" name="get[1]">
                <properties>
                  <property name="ci_commit_sha" value="case"/>
                  <property name="run-id" value="2"/>
                  <property name="attempt" value="0"/>
                </properties>
                <error type="SocketError" message="Down">unused</error>
              </testcase>
            </testsuite>
          </testsuite>
          <testsuite>
            <testcase name="get[2]" status="notrun"/>
          </testsuite>
        </testsuites>""", "default")
    assert [r.test for r in rows] == ["api::fast::get[0]", "Request::get[1]", "get[2]"]
    assert [(r.commit, r.run_id, r.attempt) for r in rows] == [
        ("suite", "1", None), ("case", "2", 0), ("root", "1", None),
    ]
    assert [r.status for r in rows] == ["pass", "fail", "skip"]
    assert rows[1].failures == ("socketerror: down",)


def test_surefire_reports_keep_failures_separate_from_final_status(load):
    recovered, exhausted, skipped = load("""
        <testsuite>
          <testcase name="recovered">
            <flakyFailure>
              <stackTrace>TimeoutError: after 3s</stackTrace>
              <system-err>unrelated diagnostic</system-err>
            </flakyFailure>
            <flakyError type="BrokenPipeError"/>
            <system-out>unrelated output</system-out>
          </testcase>
          <testcase name="exhausted">
            <failure>initial</failure>
            <rerunError message="second"/>
            <rerunFailure message="third"/>
          </testcase>
          <testcase name="skipped"><skipped/></testcase>
        </testsuite>""", "rev")
    assert recovered.commit == "rev"
    assert recovered.status == "pass"
    assert recovered.failures == ("timeouterror: after <num>s", "brokenpipeerror")
    assert exhausted.status == "fail"
    assert exhausted.failures == ("initial", "second", "third")
    assert skipped.status == "skip" and not skipped.failures


def test_no_synthetic_pass_and_no_extra_attempt_for_multiple_diagnostics(load):
    a, b, c = load("""
        <testsuite>
          <testcase name="a"><rerunFailure/></testcase>
          <testcase name="b"><failure>first</failure><error>second</error></testcase>
          <testcase name="c"><flakyError/><failure>final</failure></testcase>
        </testsuite>""")
    assert all(r.status == "fail" for r in (a, b, c))
    assert a.failures == ("<no diagnostic>",)
    assert b.failures == ("first",)
    assert len(c.failures) == 2


def test_json_envelopes_and_aliases(load):
    rows = load({"commit": "default", "runs": [
        {"run_id": 42, "tests": [
            {"name": "fetch", "classname": "Api", "status": "ERROR", "error": "boom"},
            {"test_id": "Api::fetch", "outcome": "passed", "sha": "override"},
        ]},
        {"tests": [{"test": "skip", "status": "skipped"}]},
    ]})
    assert [(r.test, r.commit, r.run_id, r.status) for r in rows] == [
        ("Api::fetch", "default", "42", "fail"),
        ("Api::fetch", "override", "42", "pass"),
        ("skip", "default", None, "skip"),
    ]
    assert rows[0].failures == ("boom",)


@pytest.mark.parametrize("blank", [None, "", "  ", "unknown", "N/A"])
def test_missing_metadata_keeps_fallback_but_never_overrides_real_revision(load, blank):
    history = [{"test": "a", "status": "pass", "commit": blank},
               {"test": "b", "status": "pass", "commit": "actual"}]
    assert [r.commit for r in load(history, "fallback")] == ["fallback", "actual"]
    nested = {"commit": "suite", "tests": history}
    assert [r.commit for r in load(nested, "fallback")] == ["suite", "actual"]


@pytest.mark.parametrize("data, problem", [
    ("<unrelated/>", "root"),
    ("<testsuite>", "line 1"),
    ("<testsuite><testcase/></testsuite>", "name"),
    ("<testsuite><testcase name='x' attempt='-1'/></testsuite>", "attempt"),
    ("<testsuite><testcase name='x' status='mystery'/></testsuite>", "status"),
    ({"runs": {}}, "array"),
    ({"runs": [{}]}, "tests"),
    ({"tests": "not an array"}, "array"),
    ({"summary": {}}, "result array"),
    ([None], "object"),
    ([{"test": "x"}], "status"),
    ([{"test": "x", "status": "maybe"}], "status"),
    ([{"name": " ", "status": "passed"}], "name"),
    ([{"test": "x", "status": "pass", "attempt": True}], "attempt"),
    ([{"test": "x", "status": "pass", "attempt": 1.5}], "attempt"),
    ([{"test": "x", "status": "pass", "commit": {}}], "commit"),
])
def test_bad_input_identifies_source(load, data, problem):
    with pytest.raises(ValueError, match=problem) as error:
        load(data)
    assert "report.xml:" in str(error.value) or "history.json:" in str(error.value)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_doctype_is_rejected_before_content(tmp_path: Path, encoding):
    path = tmp_path / "example.xml"
    path.write_text("<!DOCTYPE testsuite><testsuite/>", encoding=encoding)
    with pytest.raises(ValueError, match="DOCTYPE"):
        read_report(path)


@pytest.mark.parametrize("reverse", [False, True])
def test_metadata_is_compared_before_inheritance(load, reverse):
    fields = [("git.commit", "B"), ("git_commit", "unknown"), ("sha", " B "),
              ("run", 0), ("run-id", " 0 "), ("Attempt", 0), ("ATTEMPT", "00")]
    if reverse:
        fields.reverse()
    row, = load({"commit": "A", "run_id": "parent", "attempt": 1, "runs": [
        {"commit": "C", "tests": [{"test": "t", "status": "pass", **dict(fields)}]},
    ]}, "D")
    assert (row.commit, row.run_id, row.attempt) == ("B", "0", 0)
    props = "".join(f'<property name="{k}" value="{v}"/>' for k, v in fields)
    xml, = load(f'<testsuite commit="A"><testcase name="t" revision="C">'
                f'<properties>{props}</properties></testcase></testsuite>', "D")
    assert (xml.commit, xml.run_id, xml.attempt) == ("C", "0", 0)


@pytest.mark.parametrize("field, values", [
    ("commit", {"git_sha": "a", "sha": "b"}),
    ("run_id", {"run": 0, "run-id": 1}),
    ("attempt", {"ATTEMPT": "1", "attempt": 0}),
    ("attempt", {"attempt": True, "Attempt": "1"}),
    ("run", {"run": False, "run_id": "true"}),
    ("git_commit", {"commit": "real", "git_commit": 7}),
])
def test_every_metadata_layer_must_be_valid(load, field, values):
    row = {"test": "T", "status": "pass", "commit": "v", "attempt": 1, "run_id": "r"}
    with pytest.raises(ValueError, match=field):
        load({**values, "tests": [row]})
    with pytest.raises(ValueError, match=field):
        load({"runs": [{**values, "tests": [row]}]})


def test_repeated_properties_are_validated_even_with_an_attribute(load):
    xml = """<testsuite commit="X"><properties>
        <property name="sha">B</property><property name="sha" value="{}"/>
    </properties><testcase name="T"/></testsuite>"""
    with pytest.raises(ValueError, match="conflicting commit"):
        load(xml.format("C"))
    assert load(xml.format("B"))[0].commit == "X"


@pytest.mark.parametrize("field", ["commit", "run_id", "test", "status", "type", "message"])
def test_consumed_text_must_be_encodable(load, field):
    with pytest.raises(ValueError, match="history.json: result 1: .*UTF-8"):
        load([{"test": "T", "status": "fail", field: "bad\udfff"}])


@pytest.mark.parametrize("diagnostic", [
    "failure", "error", "flakyFailure", "flakyError", "rerunFailure", "rerunError",
])
@pytest.mark.parametrize("kind", ["child before", "child after", "label"])
def test_skip_is_incompatible_with_any_failure_or_retry(load, diagnostic, kind):
    body = f"<{diagnostic}/>"
    status = 'status="notrun"' if kind == "label" else ""
    if kind == "child before":
        body = "<skipped/>" + body
    if kind == "child after":
        body += "<skipped/>"
    with pytest.raises(ValueError, match="T: .*skipped"):
        load(f'<testsuite><testcase name="T" {status}>{body}</testcase></testsuite>')


@pytest.mark.parametrize("status, element", [
    ("passed", "failure"), ("success", "error"), ("pass", "rerunFailure"),
    ("pass", "rerunError"), ("pass", "skipped"), ("failed", "skipped"),
    ("mystery", "failure"),
])
def test_xml_explicit_labels_cannot_disappear(load, status, element):
    with pytest.raises(ValueError, match="status|conflicting"):
        load(f'<testsuite><testcase name="T" status="{status}"><{element}/></testcase></testsuite>')


def test_xml_neutral_and_compatible_labels(load):
    rows = load("""<testsuite>
        <testcase name="a" status="run"><failure>first</failure><rerunError>again</rerunError></testcase>
        <testcase name="b" status="passed"><flakyError>first</flakyError></testcase>
        <testcase name="c" status="run"><skipped/></testcase>
        <testcase name="d" status="failed" message="bad"/>
        <testcase name="e" status="run"/>
    </testsuite>""")
    assert [(r.status, r.failures) for r in rows] == [
        ("fail", ("first", "again")), ("pass", ("first",)),
        ("skip", ()), ("fail", ("bad",)), ("pass", ()),
    ]


@pytest.mark.parametrize("tag", [
    "failure", "error", "skipped", "flakyFailure", "flakyError", "rerunFailure", "rerunError",
    "testcase", "testsuite", "testsuites", "properties", "property",
])
def test_result_vocabulary_cannot_hide_under_extensions_or_change_namespace(load, tag):
    xml = '<testsuite xmlns:m="urn:other"><testcase name="T">{}</testcase></testsuite>'
    with pytest.raises(ValueError, match=f"T.*{tag}"):
        load(xml.format(f"<m:details><{tag}/></m:details>"))
    with pytest.raises(ValueError, match=f"T.*namespace.*{tag}"):
        load(xml.format(f"<m:{tag}/>"))


@pytest.mark.parametrize("body", [
    "<failure/>", "<property name='commit'/>", "<details><testcase name='T'/></details>",
    "<testcase name='T'><testsuite/></testcase>",
    "<testcase name='T'><testcase name='U'/></testcase>",
    "<properties><testcase name='T'/></properties>",
])
def test_xml_structure_checked_at_every_depth(load, body):
    with pytest.raises(ValueError, match="misplaced"):
        load(f'<testsuite name="outer">{body}</testsuite>')


def test_compare_namespace_uris_and_allow_unrelated_extensions(load):
    xml = """<testsuites xmlns="urn:test" xmlns:t="urn:test" xmlns:u="urn:test" xmlns:m="urn:other">
      <t:testsuite><u:properties><t:property name="commit">v</t:property></u:properties>
        <testcase name="A"><m:note/><u:flakyError><t:stackTrace>TimeoutError</t:stackTrace>
          <system-err>&lt;failure/&gt;</system-err></u:flakyError></testcase>
        <u:testcase name="B"><t:failure>first</t:failure><rerunError>second</rerunError></u:testcase>
      </t:testsuite><testsuite/>
    </testsuites>"""
    a, b = load(xml)
    assert a.commit == b.commit == "v"
    assert (a.status, a.failures) == ("pass", ("timeouterror",))
    assert (b.status, b.failures) == ("fail", ("first", "second"))
    with pytest.raises(ValueError, match="namespace.*rerunError"):
        load(xml.replace("<rerunError>", '<rerunError xmlns="">'))


@pytest.mark.parametrize("key", ["tests", "runs"])
@pytest.mark.parametrize("value", [None, [], [{"test": "T", "status": "fail"}]])
def test_result_cannot_be_a_json_container(load, key, value):
    row = {"test": "T", "status": "pass", "details": {"tests": []}}
    assert load([row])[0].status == "pass"
    with pytest.raises(ValueError, match=rf"run 2: result 1: .*{key}"):
        load({"runs": [{"tests": []}, {"tests": [row | {key: value}]}]})


@pytest.mark.parametrize("fields, reason", [
    ({"test": "T", "name": "U"}, "conflicting"),
    ({"test_id": "T", "name": "T", "classname": "C"}, "conflicting"),
    ({"test": "T", "classname": "C"}, "name"),
    ({"test": "T", "classname": "C", "name": " "}, "name"),
    ({"test": "T", "name": 1}, "string"),
])
def test_all_json_identity_fields_are_validated(load, fields, reason):
    with pytest.raises(ValueError, match=reason):
        load([{"status": "pass", **fields}])


def test_qualified_components_keep_literal_separators_and_parameter_text(load):
    full = "A::B::f[x::y]"
    row, = load([{"test_id": full, "test": full, "name": " f[x::y] ", "classname": " A::B ",
                  "status": "pass"}])
    assert row.test == full


@pytest.mark.parametrize("attr", ["", 'value=""', 'value="  "', 'value="unknown"', 'value="new"'])
def test_xml_property_text_survives_attribute_fallback_and_inheritance(load, attr):
    props = "".join(f'<property name="{key}" {attr}> new </property>' for key in ("commit", "run", "os"))
    xml = f"""<testsuite commit="old" run="old" os="old">
      <testcase name="T"><properties>{props}
        <property name="attempt" value="01">1</property>
        <property name="attempt" value="1">  </property>
        <property name="ignored" value="x">y</property>
      </properties></testcase></testsuite>"""
    row, = load(xml, group_by=["os"])
    assert (row.commit, row.run_id, row.variant, row.attempt) == ("new", "new", (("os", "new"),), 1)
    assert load(xml.replace('name="T"', 'name="T" commit="attr"'))[0].commit == "attr"


@pytest.mark.parametrize("key", ["git.sha", "run-id", "os", "attempt"])
def test_conflicting_property_forms_identify_sources_without_disclosing_values(load, key):
    xml = f"""<testsuite><testcase name="T" {key}="90"><properties>
      <property name="{key}" value="913">817</property>
    </properties></testcase></testsuite>"""
    with pytest.raises(ValueError, match=rf"T.*conflicting.*{key}.*attribute.*text") as exc:
        load(xml, group_by=["os"])
    assert "913" not in str(exc.value) and "817" not in str(exc.value)


@pytest.mark.parametrize("row, field", [({"message": 3, "error": "valid"}, "message"),
                                        ({"message": " ", "error": {}}, "error")])
def test_first_available_diagnostic_is_strictly_typed(load, row, field):
    with pytest.raises(ValueError, match=field):
        load([{"test": "T", "status": "fail", **row}])


def test_xml_diagnostic_keeps_direct_text_around_nested_logs(load):
    a, b, c = load("""<testsuite>
      <testcase name="A"><failure><system-err>private</system-err>timeout 3s</failure></testcase>
      <testcase name="B"><flakyError>lock <system-out>private</system-out>wait</flakyError></testcase>
      <testcase name="C"><error message="chosen"><system-err/>unselected</error></testcase>
    </testsuite>""")
    assert [r.failures for r in (a, b, c)] == [("timeout <num>s",), ("lock wait",), ("chosen",)]


@pytest.mark.parametrize("container", ["tests", "runs", "run"])
@pytest.mark.parametrize("identity", [{"test": "T"}, {"test_id": "T"}, {"classname": "C", "name": "T"}])
def test_json_container_cannot_hide_a_result(load, container, identity):
    # Suite names and job state alone need not identify individual tests.
    group = {"name": "suite", "status": "done", "runs" if container == "runs" else "tests": []}
    assert load(group) == []
    row = group | identity | {"status": "fail", "message": "private text"}
    data = {"runs": [row]} if container == "run" else row
    with pytest.raises(ValueError, match="container.*test result") as error:
        load(data)
    assert "private text" not in str(error.value)
    if container == "run":
        assert "run 1" in str(error.value)
