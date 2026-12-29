"""Turn one failed attempt into a comparable diagnostic and a triage hint."""

import re

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_EXCEPTION = re.compile(r"^(?:E\s+)?[\w.]*(?:Error|Exception|Failure)(?=\s*:|$)", re.IGNORECASE)
_HTTP_LABEL = re.compile(r"\bhttp(?:/\d+(?:\.\d+)?)?(?:\s*[:=]\s*|\s+)([1-5]\d{2})\b")
_DATE = r"\d{4}-\d\d-\d\d"
_CLOCK = r"\d{1,2}:\d\d:\d\d(?:[.,]\d+)?"
_STAMP = rf"(?:{_DATE}[t ])?{_CLOCK}(?:z|[+-]\d\d:?\d\d)?"
_LOG_PREFIX = re.compile(rf"^(?:{_STAMP}|\[{_STAMP}\])\s+(?=\S)", re.IGNORECASE)
_VOLATILE = (
    (rf"\b(?:{_STAMP}|{_DATE})", "<time>"),
    (r"\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b", "<id>"),
    (r"\b(?:0x[\da-f]+|[\da-f]{12,})\b", "<id>"),
    (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ip>"),
    (r"""(?<![\w:/])(?:[a-z]:[\\/]|/)[^\s'"(),:]+""", "<path>"),
)
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?(?:e[+-]?\d+)?")
_HTTP_STATUS = re.compile(r"\b(?:http|status(?: code)?)(?:\s*[:=]\s*|\s+)(\d{3})\b")


def signature(message: str, error_type: str = "") -> str:
    """Prefer an exception line in a traceback. Discard unrelated stack frames."""
    # A log header can hide an exception from the traceback selector. Strip
    # it before choosing the line, leaving timestamps in the body for masking.
    lines = [_LOG_PREFIX.sub("", line.strip()) for line in _ANSI.sub("", message).splitlines() if line.strip()]
    line = next((s for s in reversed(lines) if _EXCEPTION.match(s)), lines[0] if lines else "")
    line = re.sub(r"^E\s+", "", line)
    kind = error_type.strip().casefold()
    text = " ".join(line.casefold().split())
    text = _HTTP_LABEL.sub(r"http \1", text)
    if kind and not text.startswith(kind):
        text = f"{kind}: {text}" if text else kind
    for pattern, replacement in _VOLATILE:
        text = re.sub(pattern, replacement, text)

    # Match the entire number. "HTTP 503" is a code, "HTTP 503ms" and
    # "HTTP 503.2s" contain durations that would otherwise split a cluster.
    codes = {m.span(1) for m in _HTTP_STATUS.finditer(text)}

    def number(match: re.Match) -> str:
        return match[0] if match.span() in codes else "<num>"

    return _NUMBER.sub(number, text) or "<no diagnostic>"


# First match wins. These are investigation prompts, never diagnoses.
_HINTS = (
    (r"address already in use|eaddrinuse|already exists|duplicate key",
     "Shared state", "Check fixture cleanup and isolate ports, files and keys per worker."),
    (r"deadlock|race condition|concurrent|\block wait\b|database is locked",
     "Concurrency", "Replay with one worker and inspect lock ordering."),
    (r"out of memory|no space left|too many open files|memoryerror|oomkilled",
     "Resource pressure", "Inspect memory, disk space and open handles on the runner."),
    (r"connection|econn|network|dns|socket|unreachable|\bhttp 5\d\d\b",
     "Network or service", "Check dependency readiness and correlate service logs."),
    (r"timeout|timed out|deadline|time limit|waited too long",
     "Timing", "Check readiness signals and compare latency with the timeout."),
    (r"assert|expected|mismatch",
     "Unexpected value", "Compare inputs, ordering and random seeds between runs."),
)


def hypothesis(text: str) -> tuple[str, str]:
    for pattern, cause, check in _HINTS:
        if re.search(pattern, text):
            return cause, check
    return "Unknown", "Compare complete logs and runner settings for the affected attempts."
