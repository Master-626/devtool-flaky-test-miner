"""Read JUnit XML and small JSON histories without inferring a revision from file order."""

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .signatures import signature

# Keep the field boundaries intact even if labels contain punctuation.
Variant = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Result:
    """One record, possibly containing several failed attempts from Surefire."""

    test: str
    commit: str | None
    run_id: str | None
    attempt: int | None
    status: str
    failures: tuple[str, ...]
    # An opaque, file-local run boundary. Never publish paths or memory addresses.
    scope: object = field(repr=False, compare=False)
    # Preserve exact diagnostic differences for numbered-record equality only.
    _diagnostics: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    xml_suite: object | None = field(default=None, repr=False, compare=False)
    variant: Variant = ()
    # Do not recover boundaries by splitting an opaque full ID.
    _components: tuple[str, ...] | None = field(default=None, repr=False, compare=False)
    _default_fields: frozenset[str] = field(default=frozenset(), repr=False, compare=False)


_METADATA = {
    "commit": ("commit", "git_commit", "git_sha", "commit_sha",
               "github_sha", "ci_commit_sha", "sha", "revision"),
    "run_id": ("run_id", "run"),
    "attempt": ("attempt",),
}
_FIELD = {alias: name for name, aliases in _METADATA.items() for alias in aliases}
_RESERVED = set(_FIELD) | {
    "runs", "tests", "test", "test_id", "name", "classname", "status", "outcome",
    "message", "error", "type",
}
_STATUSES = {
    "pass": "pass", "passed": "pass", "success": "pass",
    "fail": "fail", "failed": "fail", "failure": "fail", "error": "fail",
    "skip": "skip", "skipped": "skip", "disabled": "skip", "notrun": "skip",
}


def _text(value, key: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")  # noqa: TRY004 - malformed input data
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{key} must be valid UTF-8 text") from exc
    return value.strip()


def _identifier(value, key: str) -> str | None:
    value = _text(value, key)
    if value.casefold() in ("", "unknown", "null", "none", "n/a", "-"):
        return None
    return value


def commit_default(value: str | None) -> str | None:
    return _identifier(value, "--commit")


def variant_default(value: str) -> str:
    label = _identifier(value, "--variant")
    if label is None:
        raise ValueError("--variant requires a non-placeholder label")
    return label


def _key(name: str) -> str:
    return name.casefold().replace(".", "_").replace("-", "_")


def group_fields(names: Iterable[str]) -> tuple[str, ...]:
    """Check the requested metadata keys and give all readers the same order."""
    if isinstance(names, str):
        names = (names,)
    fields = set()
    for name in names:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", name):
            raise ValueError(f"invalid --group-by field {name!r}")
        key = _key(name)
        if key in _RESERVED:
            raise ValueError(f"reserved --group-by field {name!r}")
        if key in fields:
            raise ValueError(f"duplicate --group-by field {name!r}")
        fields.add(key)
    return tuple(sorted(fields))


def _attempt(value) -> int:
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError("attempt must be a non-negative integer")
    return value


def _label(value, key: str) -> str | None:
    """Run IDs and selected settings have the same spelling in plans and reports."""
    if type(value) is int:
        value = str(value)
    elif value is not None and not isinstance(value, str):
        raise ValueError(f"{key} must be a string or integer")
    return _identifier(value, key)


def _metadata(pairs, group_by) -> dict:
    """Validate all aliases in one layer before overlaying inherited values."""
    meta, origins = {}, {}
    for key, value, *source in pairs:
        normalized = _key(key)
        name = normalized if normalized in group_by else _FIELD.get(normalized)
        if name is None or value is None:
            continue
        if name == "attempt":
            value = _attempt(value)
        elif name == "commit":
            value = _identifier(value, key)
        else:
            value = _label(value, key)
        if value is None:
            continue
        origin = f"{key!r}" + (f" {source[0]}" if source else "")
        if name in meta and meta[name] != value:
            raise ValueError(f"conflicting {name} values for {origins[name]} and {origin}")
        meta[name] = value
        origins[name] = origin
    return meta


@dataclass(frozen=True, slots=True)
class _Metadata:
    group_by: tuple[str, ...]
    values: dict
    defaults: frozenset[str] = frozenset()

    def overlay(self, pairs) -> "_Metadata":
        local = _metadata(pairs, self.group_by)
        if not local:
            return self
        # An embedded value supplies its own label even when it equals the default.
        remaining = self.defaults if self.defaults.isdisjoint(local) else self.defaults.difference(local)
        return _Metadata(self.group_by, self.values | local, remaining)

    def variant(self, test: str) -> Variant:
        for key in self.group_by:
            if key not in self.values:
                raise ValueError(f"{test}: missing grouping field {key!r}")
        return tuple((key, self.values[key]) for key in self.group_by)


def _result(test, meta, status, diagnostics, scope, components, xml_suite=None) -> Result:
    values = meta.values
    attempt = values.get("attempt")
    failures = tuple(signature(message, kind) for kind, message in diagnostics)
    return Result(test, values.get("commit"), values.get("run_id"), attempt, status, failures, scope,
                  _diagnostics=tuple(diagnostics) if attempt is not None else (), xml_suite=xml_suite,
                  variant=meta.variant(test), _components=components, _default_fields=meta.defaults)


def _status(value) -> str:
    key = _text(value, "status").casefold()
    if key not in _STATUSES:
        raise ValueError(f"missing or unsupported status {key!r}")
    return _STATUSES[key]


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def _invalid_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=_unique_object, parse_constant=_invalid_constant)


# A planned comparison names independent executions, never individual attempts.
Plan = dict[tuple[str, str, Variant], tuple[str, ...]]


def read_plan(path: Path, group_by: Iterable[str] = ()) -> Plan:
    """Read an independent list of comparisons to check after reducing retries."""
    try:
        fields = group_fields(group_by)
        data = _read_json(path)
        if not isinstance(data, dict) or set(data) != {"comparisons"}:
            raise ValueError("expected an object containing only comparisons")
        rows = data["comparisons"]
        if not isinstance(rows, list) or not rows:
            raise ValueError("comparisons must be a nonempty array")
        plan = {}
        for index, row in enumerate(rows, 1):
            try:
                key, runs = _planned_comparison(row, fields)
                if key in plan:
                    raise ValueError("duplicate comparison, combine the run IDs in one entry")
                plan[key] = runs
            except ValueError as exc:
                raise ValueError(f"comparison {index}: {exc}") from exc
        return plan
    except (ValueError, RecursionError, OSError) as exc:
        raise ValueError(f"{path.name}: {exc}") from exc


def _planned_comparison(row, fields):
    if not isinstance(row, dict) or set(row) - {"test", "commit", "variant", "runs"}:
        raise ValueError("expected test, commit, runs and optional variant")
    test = _text(row.get("test"), "test")
    commit = _identifier(row.get("commit"), "commit")
    if not test or not commit:
        raise ValueError("test and known commit are required")

    settings = row.get("variant", {})
    if not isinstance(settings, dict) or group_fields(settings) != fields:
        raise ValueError(f"variant keys must match the selected grouping fields {fields}")
    variant = _Metadata(fields, {}).overlay(settings.items()).variant(test)

    ids = row.get("runs")
    if not isinstance(ids, list) or len(ids) < 2:
        raise ValueError("runs must be an array of at least two distinct run IDs")
    runs = set()
    for value in ids:
        run = _label(value, "run_id")
        if not run or run in runs:
            raise ValueError("missing or duplicate run ID")
        runs.add(run)
    return (test, commit, variant), tuple(sorted(runs))


def _json_id(row) -> tuple[str, tuple[str, ...] | None]:
    ids = {_text(row.get(key), key) for key in ("test_id", "test")}
    ids.discard("")
    if len(ids) > 1:
        raise ValueError("conflicting test_id and test")
    name = _text(row.get("name"), "name")
    classname = _text(row.get("classname"), "classname")
    if not name:
        if classname:
            raise ValueError("classname requires a test name")
        if not ids:
            raise ValueError("missing test name")
        return ids.pop(), None
    components = (classname, name) if classname else (name,)
    test = "::".join(components)
    if ids and test not in ids:
        raise ValueError(f"conflicting test ID {ids.pop()!r} and components {components!r}")
    return test, components


def _json_rows(rows, defaults, *, separate=False):
    if not isinstance(rows, list):
        raise ValueError("expected an array of test results")  # noqa: TRY004 - malformed JSON
    scope = object()
    for index, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict):
                raise ValueError("expected a test object")  # noqa: TRY004 - malformed JSON
            for key in ("tests", "runs"):
                if key in row:
                    raise ValueError(f"a test result cannot contain nested {key}")
            meta = defaults.overlay(row.items())
            test, components = _json_id(row)
            status = _status(row.get("status", row.get("outcome")))
            if "status" in row and "outcome" in row and status != _status(row["outcome"]):
                raise ValueError("conflicting status and outcome")
            diagnostics = []
            if status == "fail":
                message = _text(row.get("message"), "message") or _text(row.get("error"), "error")
                kind = _text(row.get("type"), "type")
                diagnostics.append((kind, message))
            # Bare arrays can span many independent runs, even without run IDs.
            boundary = object() if separate and "run_id" not in meta.values else scope
            yield _result(test, meta, status, diagnostics, boundary, components)
        except ValueError as exc:
            raise ValueError(f"result {index}: {exc}") from exc


def _check_container(data):
    # A job can have its own name and status. An explicit test identity
    # together with an outcome could instead be a result with nested rows.
    has_id = "test" in data or "test_id" in data or ("classname" in data and "name" in data)
    if has_id and ("status" in data or "outcome" in data):
        raise ValueError("a history or run container cannot also describe a test result")


def _json_report(data, defaults):
    if isinstance(data, list):
        yield from _json_rows(data, defaults, separate=True)
        return
    if not isinstance(data, dict) or ("runs" in data) == ("tests" in data):
        raise ValueError("expected a result array or an object with exactly one of tests and runs")
    _check_container(data)
    defaults = defaults.overlay(data.items())
    if "tests" in data:
        yield from _json_rows(data["tests"], defaults)
        return
    if not isinstance(data["runs"], list):
        raise ValueError("runs must be an array")  # noqa: TRY004 - malformed JSON
    for index, run in enumerate(data["runs"], 1):
        try:
            if not isinstance(run, dict) or "tests" not in run or "runs" in run:
                raise ValueError("expected an object with tests and no nested runs")
            _check_container(run)
            yield from _json_rows(run["tests"], defaults.overlay(run.items()))
        except ValueError as exc:
            raise ValueError(f"run {index}: {exc}") from exc


class _JUnitBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("DOCTYPE is not supported in JUnit reports")


def _direct_text(element):
    """Include text after child elements without importing the children's logs."""
    return ((element.text or "") + "".join(child.tail or "" for child in element)).strip()


def _properties(element):
    """Both value forms and all repeated properties belong to one layer."""
    for prop in element.findall("properties/property"):
        key = prop.get("name", "")
        if "value" in prop.attrib:
            yield key, prop.attrib["value"], "value attribute"
        text = _direct_text(prop)
        if text:
            yield key, text, "body text"


def _xml_metadata(element, inherited: _Metadata) -> _Metadata:
    return inherited.overlay(_properties(element)).overlay(element.attrib.items())


def _diagnostic(element) -> tuple[str, str]:
    # Avoid capturing system-out and system-err nested inside rerun elements.
    message = element.get("message", "").strip() or _direct_text(element)
    return element.get("type", "").strip(), message or element.findtext("stackTrace", "").strip()


def _xml_case(case, meta, suite, scope, xml_suite):
    name = case.get("name", "").strip()
    if not name:
        raise ValueError("missing test name")
    classname = case.get("classname", "").strip()
    components = (classname, name) if classname else (*suite, name)
    test = "::".join(components)
    label = case.get("status", "run").strip().casefold()
    explicit = None if label == "run" else _status(label)
    skipped = explicit == "skip" or case.find("skipped") is not None
    initial = rerun = False
    diagnostics = []
    for child in case:
        if child.tag in ("failure", "error"):
            if initial:  # Multiple ordinary diagnostics describe one attempt.
                continue
            initial = True
        elif child.tag in ("rerunFailure", "rerunError"):
            rerun = True
        elif child.tag not in ("flakyFailure", "flakyError"):
            continue
        diagnostics.append(_diagnostic(child))

    if skipped and (diagnostics or explicit in ("fail", "pass")):
        raise ValueError(f"{test}: conflicting skipped and executed results")
    if explicit == "pass" and (initial or rerun):
        raise ValueError(f"{test}: conflicting pass and failure results")
    if initial or rerun:
        status = "fail"
    elif skipped:
        status = "skip"
    else:
        status = explicit or "pass"
        if status == "fail":
            diagnostics.append(_diagnostic(case))
    return _result(test, meta, status, diagnostics, scope, components, xml_suite)


_SUITES = {"testsuites", "testsuite"}
_XML_PARENTS = {
    "testsuites": _SUITES, "testsuite": _SUITES, "testcase": _SUITES,
    "properties": _SUITES | {"testcase"}, "property": {"properties"},
    **{name: {"testcase"} for name in (
        "failure", "error", "skipped", "flakyError", "flakyFailure", "rerunError", "rerunFailure",
    )},
}


def _validate_xml(root):
    """Check the whole tree before an apparently unmarked case can become a pass."""
    namespace, _, tag = root.tag.rpartition("}")
    if tag not in _SUITES:
        raise ValueError("expected a testsuite or testsuites root")

    def visit(node, parent, context):
        # ElementTree expands prefixes to {uri}local. A shared prefix spelling
        # is neither necessary nor sufficient for two elements to belong together.
        uri, _, name = node.tag.rpartition("}")
        if name in _XML_PARENTS:
            if uri != namespace:
                raise ValueError(f"{context}: conflicting namespace for <{name}>")
            if parent is not None and parent not in _XML_PARENTS[name]:
                raise ValueError(f"{context}: misplaced <{name}> under <{parent}>")
        if uri == namespace:
            node.tag = name
        if name in _SUITES or name == "testcase":
            context = f"{name} {node.get('name', '').strip()!r}"
        # Also descend through unrecognized extensions to catch hidden results.
        for child in node:
            visit(child, name, context)

    visit(root, None, "")


def _xml_report(root, defaults):
    _validate_xml(root)
    scope = object()

    def visit(element, inherited, suite, token):
        try:
            meta = _xml_metadata(element, inherited)
        except ValueError as exc:
            name = element.get("name", "").strip()
            raise ValueError(f"{element.tag} {name!r}: {exc}") from exc
        if element.tag == "testcase":
            yield _xml_case(element, meta, suite, scope, token)
            return
        if element.tag == "testsuite":
            token = object()  # Sibling suites can even have identical names.
            name = element.get("name", "").strip()
            if name:
                suite = (*suite, name)
        for child in element:
            if child.tag in ("testsuites", "testsuite", "testcase"):
                yield from visit(child, meta, suite, token)

    yield from visit(root, defaults, (), scope)


def read_report(path: Path, commit: str | None = None, *,
                group_by: Iterable[str] = (), variant: str | None = None) -> list[Result]:
    """Validate one file completely, identifying it in any input error."""
    try:
        values = {"commit": commit_default(commit)}
        if variant is not None:
            if group_by:
                raise ValueError("use either group_by or a variant default")
            group_by = ("variant",)
            values["variant"] = variant_default(variant)
        defaults = _Metadata(group_fields(group_by), values, frozenset(k for k, v in values.items() if v is not None))
        if path.suffix.lower() == ".json":
            return list(_json_report(_read_json(path), defaults))
        if path.suffix.lower() == ".xml":
            parser = ET.XMLParser(target=_JUnitBuilder())
            root = ET.parse(path, parser=parser).getroot()
            return list(_xml_report(root, defaults))
        raise ValueError("expected an .xml or .json file")
    except (ET.ParseError, ValueError, LookupError, RecursionError, OSError) as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
