"""Render the same report consumed by JSON clients."""

import html
import re


def _code(value: str) -> str:
    """Keep untrusted values inside one literal table cell."""
    # Escape each original character once. A literal backslash followed by
    # 'n' must remain distinguishable from a real newline and from a space.
    text = "".join(ch if ch.isprintable() and ch != "\\" else repr(ch)[1:-1] for ch in value)
    if any(char in text for char in "`|\\"):
        escaped = re.sub(r"[`|\\*_\[\]]", lambda m: f"&#{ord(m[0])};", html.escape(text))
        return f"<code>{escaped}</code>"
    return f"`{text}`"


def _variant(item):
    return " ".join(_code(f"{key}={value}") for key, value in item["variant"].items())


def _recovery(item):
    run = _code(item["run_id"]) if item["run_id"] else "unlabeled run"
    if item["commit"]:
        run += f" @ {_code(item['commit'])}"
    return f"{run} {_variant(item)}" if "variant" in item else run


def _matrix_summary(matrix, comparison):
    fields = ", ".join(map(_code, matrix["group_by"]))
    lines = ["", (f"**Grouped by {fields}.** One combination of these settings defines a variant. "
             "Retries stay within a variant.")]
    active = comparison["active_tests"]
    if active:
        lines += [
            "", "| Same-commit comparison | Tests with repeats | Tests with both outcomes |",
            "| --- | ---: | ---: |",
            f"| Within a variant | {comparison['comparable_tests']} of {active} | {comparison['mixed_tests']} |",
            (f"| All variants pooled | {matrix['pooled_comparable_tests']} of {active} "
            f"| {matrix['pooled_mixed_tests']} |"),
            "", "Both rows use the same non-skipped final outcomes. Only the first row counts toward flips.",
        ]
        if matrix["pooled_comparable_tests"] and not comparison["comparable_tests"]:
            lines += ["", ("**No repeats within a variant on a known commit.** Check for labels that change on every run "
                      "or repeat a job with the same settings and commit. Recoveries can still score.")]
    else:
        lines += ["", "No non-skipped executions were available for comparison."]
    return lines


def _disagreements(items):
    lines = [
        "", "## Same-commit disagreements by variant", "",
        ("Bold P/F counts show where both outcomes occurred. When outcomes differ only across variants, "
        "repeat each job at this commit to check whether the difference persists."), "",
        "| Test | Commit | Flip point | Final P/F by variant |", "| --- | --- | ---: | --- |",
    ]
    for item in items:
        parts = []
        for group in item["variants"]:
            counts = f"{group['passed']}/{group['failed']}"
            if group["passed"] and group["failed"]:
                counts = f"**{counts}**"
            parts.append(f"{_variant(group)} {counts}")
        lines.append(f"| {_code(item['test'])} | {_code(item['commit'])} "
                     f"| {int(item['within_variant'])} | {' · '.join(parts)} |")
    return lines


def _expectations(check):
    counts = check["counts"]
    done = counts["pass"] + counts["fail"]
    state = "complete" if check["complete"] else "incomplete"
    lines = [
        "", "## Planned comparisons", "",
        (f"**Plan {state}.** {done} of {sum(counts.values())} expected test executions ran. "
        f"{counts['skip']} skipped, {counts['missing']} missing. "
        "The ranking covers the entire input history."),
    ]
    if not check["complete"]:
        lines += ["", "Check missing exports, commit and job labels, and skip conditions before using the verdict."]
    lines += [
        "", "| Test | Commit | Variant | Final outcome by expected run | Complete |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in check["comparisons"]:
        outcomes = ", ".join(f"{_code(run)} {status}" for run, status in row["runs"].items())
        lines.append(f"| {_code(row['test'])} | {_code(row['commit'])} | {_variant(row) or '—'} "
                     f"| {outcomes} | {'yes' if row['complete'] else 'no'} |")
    return lines


def _plan_labels(defaults):
    counts = defaults["counts"]
    lines = [
        "", "### Planned runs using defaults", "",
        (f"**{counts['any']}** planned executions used command-line labels. "
         f"{counts['commit']} used the default commit and {counts['variant']} used the default variant. "
         "A run can use both. Check these labels against the job configuration."),
    ]
    if defaults["slots"]:
        lines += ["", "| Test | Commit | Variant | Run | Defaulted fields |", "| --- | --- | --- | --- | --- |"]
        for row in defaults["slots"]:
            lines.append(f"| {_code(row['test'])} | {_code(row['commit'])} | {_variant(row) or '—'} "
                         f"| {_code(row['run_id'])} | {', '.join(row['fields'])} |")
    return lines


def _supporting_runs(runs):
    lines = ["", "## Supporting failures by run", ""]
    if not runs:
        return [*lines, "No failed attempts supported a candidate."]
    lines += [
        "Each count is a failed attempt. A retry pass can also supply the pass for a mixed commit.",
        "", "| Test | Commit | Variant | Run | Evidence | Clusters |", "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in runs:
        commit = _code(row["commit"]) if row["commit"] else "unknown"
        run = _code(row["run_id"]) if row["run_id"] else "unattributed"
        basis = "Retry pass" if row["basis"] == "retry_pass" else "Mixed commit, final failure"
        counts = ", ".join(f"{key} × {n}" for key, n in row["clusters"].items())
        lines.append(f"| {_code(row['test'])} | {commit} | {_variant(row) or '—'} "
                     f"| {run} | {basis} | {counts} |")
    return lines


def _count(number, label):
    return f"{number} {label}" if number == 1 else f"{number} {label}s"


def _final(row):
    return f"{row['passed']}/{row['failed']}/{row['skipped']}"


def markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# Flaky test report", "",
        (f"**{_count(s['flaky_tests'], 'flaky candidate')}** among {_count(s['tests'], 'test')}. "
        f"Across {_count(s['executions'], 'execution')}, {s['passed']} passed, "
        f"{s['failed']} failed and {s['skipped']} skipped."),
        "",
        (f"{_count(s['failed_attempts'], 'failed attempt')} in {_count(s['clusters'], 'failure cluster')}. "
        "Suspected causes are hypotheses. P/F/S counts final passes, failures and skips."),
    ]
    comparison = report["comparison"]
    matrix = report.get("matrix")
    if matrix:
        lines += _matrix_summary(matrix, comparison)
    elif comparison["active_tests"]:
        lines += ["", (f"**{comparison['comparable_tests']} of {comparison['active_tests']}** "
                  "tests with non-skipped results had at least two executions on a known commit. "
                  f"{_count(comparison['mixed_tests'], 'test')} showed both outcomes on the same commit.")]
    else:
        lines += ["", "No non-skipped executions were available for comparison."]
    if s["missing_commit"]:
        lines += ["", (f"**Missing commit** for {_count(s['missing_commit'], 'non-skipped execution')}. "
                  "Only retry evidence can be used in these cases.")]

    if "expectations" in report:
        lines += _expectations(report["expectations"])
        if "details" in report:
            lines += _plan_labels(report["details"]["planned_defaults"])

    if report["warnings"]:
        lines += ["", "## Ambiguous XML runs", "", report["warnings"][0]["message"], ""]
        for warning in report["warnings"]:
            commit = _code(warning["commit"]) if warning["commit"] else "unknown commit"
            label = f" {_variant(warning)}" if "variant" in warning else ""
            lines.append(f"- {_code(warning['test'])} at {commit}{label} ({warning['cases']} cases)")

    lines += ["", "## Ranked candidates", ""]
    if report["flaky_tests"]:
        rule = "Only recoveries and failures on mixed commits support the hint."
        if matrix:
            rule = ("Mixed P/F includes only variants with both outcomes at that commit. "
                    "Failures in those variants and in recovered runs support the hint.")
        lines += [
            ("Score one point per mixed commit and one per recovered run. "
            f"{rule} Each fraction shows supporting failures over all failures for that test and cluster."), "",
            "| Rank | Test | Score | Final P/F/S | Mixed commits (P/F) | Retry passes | Supporting / all failures | Suspected cause |",
            "| ---: | --- | ---: | ---: | --- | --- | --- | --- |",
        ]
        for row in report["flaky_tests"]:
            flips = ", ".join(f"{_code(f['commit'])} ({f['passed']}/{f['failed']})" for f in row["flips"])
            retries = ", ".join(map(_recovery, row["recoveries"]))
            retry_count = f"{row['retry_passes']} ({retries})" if retries else "0"
            failures = ", ".join(f"{key} {row['evidence_clusters'].get(key, 0)}/{n}"
                                 for key, n in row["clusters"].items())
            lines.append(
                f"| {row['rank']} | {_code(row['test'])} | {row['score']} | {_final(row)} "
                f"| {flips or '—'} | {retry_count} | {failures} "
                f"| {row['suspected_cause']} ({row['cause_cluster']}) |"
            )
    else:
        lines.append("No flips within a variant or passing retries observed." if matrix else
                     "No same-commit flips or passing retries observed.")

    if "details" in report:
        lines += _supporting_runs(report["details"]["supporting_runs"])

    if matrix and matrix["disagreements"]:
        lines += _disagreements(matrix["disagreements"])

    if report["other_failures"]:
        lines += ["", "## Other failing tests", "",
                  "| Test | Final P/F/S | Reason excluded |", "| --- | ---: | --- |"]
        for row in report["other_failures"]:
            lines.append(f"| {_code(row['test'])} | {_final(row)} | {row['reason']} |")

    lines += ["", "## Failure clusters", ""]
    if report["clusters"]:
        lines += [
            "| ID | Attempts | Normalized signature | Affected tests | Suspected cause | Next check |",
            "| --- | ---: | --- | --- | --- | --- |",
        ]
        for cluster in report["clusters"]:
            members = ", ".join(f"{_code(t)} × {n}" for t, n in cluster["tests"].items())
            lines.append(
                f"| {cluster['id']} | {cluster['failed_attempts']} | {_code(cluster['signature'])} "
                f"| {members} | {cluster['suspected_cause']} | {cluster['next_check']} |"
            )
    else:
        lines.append("No failed attempts observed.")
    return "\n".join(lines) + "\n"
