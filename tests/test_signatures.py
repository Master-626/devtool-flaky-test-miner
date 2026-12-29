import pytest

from flake_miner.signatures import hypothesis, signature


@pytest.mark.parametrize("one, two", [
    ("Timeout after 5.42ms", " TIMEOUT   after 86ms "),
    ("2026-01-02T14:32:00.14Z reset", "2025-03-21T14:32:20+02:00 reset"),
    ("request 123e4567-e89b-12d3-a456-426614174000", "request 78adfa31-1549-4553-a28d-fc64789a7979"),
    ("peer 192.0.2.5:8012", "peer 192.0.2.64:56491"),
    ("object at 0xAB34CD", "object at 0xfed987"),
    ("task f29b8969e889df83", "task 339762c8d76ee85f"),
    ("file " + "/" + "job-a/src/a.py:50", "file " + "D:" + r"\job-b\src\a.py:322"),
    ("\x1b[31mE   AssertionError: invalid 4\x1b[0m", "AssertionError: invalid 6"),
    ("Traceback\n  line 63 in test\nValueError: bad data", "ValueError: bad data"),
])
def test_volatile_values_do_not_split_a_cluster(one, two):
    assert signature(one) == signature(two)


def test_keep_meaningful_failure_differences():
    assert signature("HTTP 404") != signature("HTTP 503")
    assert signature("status code: 409") != signature("status code: 500")
    assert signature("boom", "ValueError") != signature("boom", "TypeError")
    assert signature("bad value") != signature("bad format")
    assert signature("TimeoutError: slow", "TimeoutError") == signature("slow", "TimeoutError")
    assert signature("") == "<no diagnostic>"


@pytest.mark.parametrize("message, cause", [
    ("Connection refused", "Network or service"),
    ("HTTP 503", "Network or service"),
    ("Port address already in use", "Shared state"),
    ("Too many open files", "Resource pressure"),
    ("Deadlock detected", "Concurrency"),
    ("Deadline exceeded", "Timing"),
    ("AssertionError: values differ", "Unexpected value"),
    ("Something else", "Unknown"),
])
def test_hints_are_deterministic_and_actionable(message, cause):
    label, check = hypothesis(signature(message))
    assert label == cause and check.endswith(".")


@pytest.mark.parametrize("version", ["1.1", "2", "3.0"])
def test_versioned_http_status_and_volatile_elapsed_time(version):
    msg = signature(f"HTTP/{version} 503 after 32ms")
    assert msg == signature("HTTP 503 after 44ms")
    assert msg != signature(f"http/{version} 404 after 32ms")
    assert hypothesis(msg)[0] == "Network or service"


@pytest.mark.parametrize("name", ["Error", "Exception", "Failure", "runtime.Failure", "E   Exception"])
def test_bare_or_qualified_exception_beats_traceback_header(name):
    slow = signature(f"Traceback\n{name}: timeout")
    locked = signature(f"Traceback\n{name}: deadlock")
    assert slow != locked
    assert hypothesis(slow)[0] == "Timing" and hypothesis(locked)[0] == "Concurrency"
    assert signature("first useful line\nother line") == "first useful line"


@pytest.mark.parametrize("header", [
    "2026-10-02T10:15:00Z", "[2026-10-02 10:15:00,452+02:00]", "9:15:00.042", "[10:15:00]",
])
def test_log_headers_do_not_hide_exception_lines_or_split_their_clusters(header):
    text = f"Traceback\n{header} TimeoutError: not ready after 3s"
    assert signature(text) == signature("not ready after 5s", "TimeoutError")
    assert signature(f"{header} HTTP/1.1 503") == "http 503"
    assert signature(f"{header} HTTP/1.1 404") == "http 404"
    assert signature(f"{header} Exception: deadlock") != signature(text)


def test_times_within_the_message_are_still_evidence():
    assert signature("deadline 12:23:34 passed") == "deadline <time> passed"
    assert signature("12:23:34") == "<time>"
    assert signature("2026-10-02 is invalid") == "<time> is invalid"
    assert signature("[12:23:34]payload") == "[<time>]payload"


def test_prefixed_xml_and_plain_json_share_a_cluster_but_cannot_hide_conflicts(load):
    from flake_miner.analysis import analyze

    xml = load('<testsuite run="r" commit="v"><testcase name="T" attempt="1">'
               '<error>Traceback\n[12:00:03] Exception: deadlock</error></testcase></testsuite>')
    other = {"test": "T", "run": "r", "attempt": 1, "status": "fail", "commit": "v",
             "message": "Exception: deadlock"}
    with pytest.raises(ValueError, match="conflicting"):
        analyze(xml + load([other]))
    rows = load([other | {"test": "U"}, {"test": "T", "status": "pass", "commit": "v", "run": "s"}])
    report = analyze(xml + rows)
    cluster, = report["clusters"]
    assert cluster["tests"] == {"T": 1, "U": 1}
    candidate, = report["flaky_tests"]
    assert candidate["evidence_clusters"] == {"C1": 1}
    assert candidate["suspected_cause"] == "Concurrency"


@pytest.mark.parametrize("footer", [
    "Error details: 1", "Failure count: 3", "Exception report", "[12:00:03] E   Error details: 1",
])
def test_prose_cannot_displace_an_exception(footer):
    assert signature("Traceback\nTimeoutError: slow\n" + footer) == "timeouterror: slow"
    assert signature("Traceback\nRuntimeError: deadlock\n" + footer) == "runtimeerror: deadlock"
    assert signature("first useful line\n" + footer) == "first useful line"


def test_real_later_exception_still_wins():
    chained = "ValueError: first\nTraceback\nE   pkg.OtherException : final"
    assert signature(chained) == "pkg.otherexception : final"
    assert signature(chained + "\n[12:00:03] Error") == "error"


@pytest.mark.parametrize("spelling", ["HTTP 503", "HTTP: 503", "HTTP=503", "http :503", "HTTP/1.1 503"])
def test_explicit_http_status_labels_share_a_hint(spelling):
    slow = signature(spelling)
    missing = signature(spelling.replace("503", "404"))
    assert (slow, missing) == ("http 503", "http 404")
    assert hypothesis(slow)[0] == "Network or service"
    assert hypothesis(missing)[0] == "Unknown"


@pytest.mark.parametrize("message, expected", [
    ("clock wait timed out after 3s", "Timing"), ("lock wait timed out after 3s", "Concurrency"),
    ("blocked lock waiter timed out", "Timing"), ("myhttp 503", "Unknown"), ("HTTP 503ms", "Unknown"),
])
def test_near_misses_do_not_move_failures_to_another_cause(message, expected):
    assert hypothesis(signature(message))[0] == expected


@pytest.mark.parametrize("label", ["HTTP ", "HTTP: ", "status=", "status code "])
def test_three_digit_durations_are_not_status_codes(label):
    assert signature(label + "503ms") == signature(label + "404ms")
    assert signature(label + "503.4s") == signature(label + "404.2s")
    assert signature(label + "503") != signature(label + "404")
