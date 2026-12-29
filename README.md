# Flake Miner

Find tests that both passed and failed on one commit or passed after a failed attempt in one run. The report ranks those tests, groups similar diagnostics across the whole history and suggests where to investigate.

Run from this directory with Python 3.10+ and the standard library. No install is needed. The CLI reads local reports. It never runs your tests, consults Git or calls a service.

```sh
python3 -m flake_miner fixtures
python3 -m flake_miner fixtures -f json -o report.json
python3 -m flake_miner examples/triage.xml
python3 -m flake_miner samples/matrix --group-by os --group-by python
python3 -m flake_miner --help
```

The [sample Markdown](examples/report.md) and [JSON](examples/report.json) rank **3 of 7 tests** from the [synthetic fixtures](fixtures/). Five of six active tests had repeated executions on a known commit. Two showed both outcomes. A third, `Lease::refresh`, passed every execution but needed retries twice. The leading test, `Index::visible[large]`, shares a timeout signature with `Search::suggest`.

For CI, [check the intended jobs](#check-the-jobs-you-expected), [match comparable environments](#compare-ci-variants) and [trace a hint to its job logs](#trace-a-hint-to-its-job-logs). See the [CLI and exit codes](#cli-and-exit-codes) for automation and the [round 7 changes](CHANGES.md) for stricter input checks.

## Check the jobs you expected

Two green results can come from the wrong jobs. Try the two commands separately. Both histories have two passes for `Queue::drain`. The [plan](plans/replay.json) requires runs `base` and `0017`.

```sh
python3 -m flake_miner samples/replay/first.xml samples/replay/expected.json --expect plans/replay.json
python3 -m flake_miner samples/replay/first.xml samples/replay/substitute.json --expect plans/replay.json
```

The first exits **0**. The second exits **3** and marks `0017` missing because the supplied run is `17`. Without the plan the reports are identical. The two JSON files are alternatives, so pass only one at a time.

Create the plan from the jobs CI intended to run, before looking at which files arrived. This minimal plan checks one comparison.

```json
{
  "comparisons": [
    {"test":"Queue::drain", "commit":"demo-2", "runs":["base","0017"]}
  ]
}
```

- Give `--expect` one UTF-8 JSON file containing only a nonempty `comparisons` array. Each entry requires a full test ID, a known commit and at least two distinct run IDs. Give one entry per test, commit and variant. No other keys are accepted except `variant`.
- With grouping, include a `variant` object with exactly the selected fields, for example `"variant":{"os":"linux","python":"3.11"}`. With `--variant linux` the matching object is `"variant":{"variant":"linux"}`. Otherwise omit the object or use `{}`. [Metadata spelling and value rules](#metadata-in-either-format) apply to its keys and values and to run IDs. A quoted `"0017"` stays distinct from integer `17`. Plans have no inherited values.
- The check uses the **final outcome** of each named execution. A pass or failure satisfies that slot. An all-skipped execution is `skip`. No exact match is `missing`, including an absent test or a job with different labels. Additional jobs, anonymous rows, copies and retries cannot fill a gap. A plan can cover just a subset. The ranking and `--fail-on-flaky` still cover the **whole** history.
- Use `--strict-order` to reject runs that need document order to choose between separate passing and failing records. This also works without a plan. Skips, single-case Surefire recoveries and same-outcome repetitions require no new metadata. For a true multi-record retry, supply attempt numbers. Assign distinct run IDs to independent jobs.

For a worked example, the following command writes [checked JSON](examples/checked.json) to stdout and intentionally exits **3**. Five of eight planned test executions ran, one skipped and two are missing. Two candidates remain visible.

```sh
python3 -m flake_miner samples/matrix --group-by os --group-by python \
  --strict-order --expect plans/matrix.json --fail-on-flaky -f json
```

## Trace a hint to its job logs

Add `--details` to see the failed attempts supporting each candidate and, with a plan, where a match depended on a command-line label. The option leaves scores and exits unchanged. This example intentionally exits **1** with the gate on.

```sh
python3 -m flake_miner samples/audit --commit demo-3 --variant linux \
  --strict-order --expect plans/audit.json --details --fail-on-flaky
```

In the [audit report](examples/audit.md), `Store::open` scores 2. On Linux, `job-a` timed out and `job-b` deadlocked. `job-c` timed out and then passed. Its pass contributes to the mixed commit and its recovery earns the second point. Its timeout counts once. The Windows failure in [the history](samples/audit/more.json) has no matching pass, so only one of two deadlocks supports the hint. Inspect the timeout logs for `job-a` and `job-c` first. Delayed readiness is one hypothesis.

**Verify the labels too.** The [plan](plans/audit.json) is complete, yet the [XML](samples/audit/jobs.xml) lacks a revision for `job-a` and the JSON lacks a platform for `job-b`. Both matches depend on defaults. Change `--commit demo-3` to `--commit -` to leave the revision unknown. The same four executions now leave `job-a` missing from the plan and the command returns **3**. The [sensitivity check](CHANGES.md#what-the-defaults-change) varies both labels independently.

In [detailed JSON](examples/audit.json), `details.supporting_runs` maps each test, commit, variant, run ID and evidence type (`basis`) to counts by cluster. A `retry_pass` ended in success. A `mixed_failure` ended in failure with a matching pass elsewhere. Unnamed runs have a null `run_id` and pool by test, revision, variant and basis. Summing each test's counts by cluster reproduces `evidence_clusters`. This works without a plan.

With `--expect`, `details.planned_defaults` lists affected `slots` and `counts`. A slot is one planned test execution. Count it once under `any` if any non-skipped record, including an equal numbered copy, used a default. Count each affected field once too. An embedded label takes precedence even when it equals the default. Missing, skipped and unplanned slots do not count. A zero count alone says nothing about plan completeness.

## CLI and exit codes

Give one or more files or directories. Use one default commit for all paths or one per path in argument order. Defaults fill gaps only. Keep generated files outside input trees.

```sh
python3 -m flake_miner first.xml second.xml --commit cafe001
python3 -m flake_miner --commit cafe001 runs/first --commit cafe002 runs/second -f json
python3 -m flake_miner history.json junit/ --fail-on-flaky -o report.md
```

| Option | Behavior |
| --- | --- |
| `--commit REV` | Fill missing revisions. One directory gets one default. Use `-` for an unknown revision. |
| `--group-by FIELD` | Require this metadata field and compare within matching values. Repeat to require several fields. |
| `--variant LABEL` | Group by the field `variant` with a fallback label for untagged results. Supply once for all paths or once per path. Mutually exclusive with `--group-by`. |
| `-f`, `--format` | `markdown` (default), `md` or `json`. |
| `-o`, `--output FILE` | Write a UTF-8 file in an existing directory. Omit for standard output. |
| `--strict-order` | Reject separate unnumbered pass and fail records in one execution. |
| `--expect PLAN.json` | Check that planned comparisons have all required final outcomes. |
| `--details` | Show supporting failures by run and the planned executions that used default labels. |
| `--fail-on-flaky` | Gate on any candidate across all inputs. |

Apply the first matching row. A report is available on 0, 1 and 3.

| Exit | Meaning | Action |
| ---: | --- | --- |
| **2** | Argument, input, analysis or output error, including a strict order violation | Discard stdout. Treat any saved result as stale. Check stderr. |
| **3** | A valid plan has skipped or missing executions, even if candidates were found | Inspect the planned comparisons. Check the export or repeat the missing jobs. |
| **1** | The optional flakiness gate found candidates and any requested plan is complete | Inspect their evidence and warnings. |
| **0** | Report written and no selected condition triggered | Check comparison coverage. This includes empty history without a plan and candidates without a gate. |

Discovery walks subdirectories, reads regular `.xml` and `.json` files case-insensitively and skips symlinks found during the walk. An explicitly named input path can be a symlink. Overlapping paths and hard links to one file count once. Conflicting defaults or extensions, an empty scan, or any scan, stat or read error stop the command. A selected plan is excluded from directory scans and cannot also be an explicit history. An existing empty history such as `[]` is valid. A directory with no reports is an input error.

Use `-o` to protect a previous report. The CLI refuses to replace inputs, a selected plan or their hard links. It also rejects output symlinks, non-regular targets and output names ending in a separator, `.` or `..` as a path component. It encodes the report, writes and closes a temporary file beside the target, then calls [os.replace](https://docs.python.org/3.13/library/os.html#os.replace). The new file receives temporary-file permissions. Power-loss durability is outside the guarantee.

The CLI writes UTF-8 and completes short stdout writes. A late error can leave a partial stream. Keep stderr separate and use a fresh output path outside input trees. **[Shell redirection](https://man7.org/linux/man-pages/man1/bash.1.html#REDIRECTION) can truncate a file before the command starts.** Even during argument parsing, the CLI checks help and error streams redirected to regular files against direct paths and reports beneath input directories. If the destination collides or the scan fails, the CLI suppresses the unsafe write and exits 2. These checks assume stable directory entries during the run.

## Compare CI variants

One **variant** is one combination of the settings you select. Pick stable settings that you would keep fixed when repeating a job. An OS, language version or database engine can be useful. A different timestamp or worker ID on every run could leave zero comparisons. [Allure's retry guide](https://allurereport.org/docs/history-and-retries/) describes both accidental grouping and fragmented history.

**Reports with embedded labels.** The [XML example](samples/matrix/01-jobs.xml) uses suite properties. The [JSON example](samples/matrix/02-jobs.json) supplies a Python version for the whole file and overrides it in one run. Use both keys together to require both values to match.

```sh
python3 -m flake_miner samples/matrix --group-by os --group-by python -f json
```

Select fields from XML properties or attributes, or flat JSON fields on the envelope, run or result. A dot in a key is literal punctuation, so `--group-by job.os` reads a field such as `"job.os": "linux"`. It does not traverse nested objects. The [metadata rules](#metadata-in-either-format) apply at every layer. To label pytest exports, see [record_testsuite_property](https://docs.pytest.org/en/stable/how-to/output.html#record-testsuite-property) and the [working producer test](tests/test_pytest_export.py).

**Separate paths without labels.** Each input file or directory can have a default label. For example, if each directory contains repeated jobs for one platform at revision `cafe001`, run

```sh
python3 -m flake_miner --commit cafe001 --variant linux runs/linux --variant windows runs/windows
```

Position in the list of labels determines which path gets which default. A real embedded `variant` takes precedence. Keep mixed directories labeled internally. To require an embedded label everywhere, use `--group-by variant`. With neither flag, extra metadata is ignored and the original grouping and report schema apply.

**Interpretation.** Grouping applies before retry detection, including when two jobs reuse a run ID. A flip requires both final outcomes on the same known commit **in the same variant**. Differences seen only across variants earn zero flip points. The optional gate still counts genuine recoveries. A zero-point split is a reason to repeat each job before drawing conclusions.

In the [matrix report](examples/matrix.md), four tests show both outcomes when pooled. Matching OS and Python reduces that to two. `Path::join` had consistent results within each platform, while `Runtime::encode` ran only once per version. Both deserve investigation for different reasons. Neither split establishes a cause.

## What counts as evidence

1. **Form executions.** Group by test ID, commit, selected variant and run ID. With no run ID, an XML file or one JSON `tests` group supplies a boundary. Each anonymous row in a bare JSON array is independent. Give independent jobs different run IDs.
2. **Order attempts.** Use a non-negative integer `attempt` on every record of the execution, or use document order within one file and group. Use numbers for a run split across reports or groups. An attempt number alone never joins anonymous rows or files. Ignore skipped attempts when taking the last outcome. An entirely skipped execution counts once as skipped.
3. **Resolve duplicates.** Within an execution, records at the same attempt number must agree in canonical outcome and ordered pairs of error type and selected diagnostic text. Outer whitespace is trimmed. Case, numeric values and internal line breaks matter. Equal records count once. Different attempts can share a cluster.
4. **Count mixed commits.** Each known commit with both a final pass and a final failure in at least one variant earns one point, even if several variants qualify. Without grouping all results share one variant. The order of the files has no meaning. A change between revisions earns nothing on its own.
5. **Count recoveries.** Each execution ending in a pass after recorded failures earns one point, even if its revision is unknown. A later attempt number alone proves nothing. A recovery can supply the pass in a mixed commit.
6. **Rank.** Add mixed commits and recovered runs. Sort by descending score, then more mixed commits, then test ID alphabetically. Only positive scores qualify. More runs give more opportunities to score. The score measures observations and has no probability interpretation.

**Watch for merged XML.** When the same test, commit and variant occur in different suites within one XML file without run IDs or attempt numbers, the report warns about an ambiguous execution. Swapping suites can change the default verdict. Same-suite repetitions also use document order by default. The warning is specific to unlabeled XML suites. The stricter `--strict-order` check applies to mixed records in **either** format, including named runs.

## Input formats

### JUnit XML

Use a `testsuite` or `testsuites` root. A case ID is `classname::name`. Without a class, the names of enclosing `testsuite` elements in order supply the prefix, or the case name stands alone. Keep parameter labels in the name. The reader ignores declared suite counts and rejects DOCTYPE declarations.

```xml
<testsuite name="catalog">
  <properties>
    <property name="git.commit" value="cafe001"/>
    <property name="run_id" value="build-01"/>
  </properties>
  <testcase classname="Index" name="visible[large]">
    <error type="TimeoutError" message="Index not ready after 2.5s"/>
  </testcase>
</testsuite>
```

- Place nested suites, suite collections and `testcase` elements directly under a suite or collection. Put `properties` directly under a suite, collection or case, with `property` children. Outcome and retry elements belong directly under a case. The reader checks these names throughout the tree, including under unknown wrappers.
- Use unqualified elements throughout or put all those elements in the root [namespace](https://docs.python.org/3.13/library/xml.etree.elementtree.html#parsing-xml-with-namespaces). Prefixes may differ for the same URI. A second namespace reusing a recognized tag is an error. Unrelated extensions and nested console logs can coexist with results. Use unqualified attributes.
- With no status or with `status="run"`, outcome elements decide. An unmarked case passes. The optional status attribute also accepts the JSON labels below. Export unsupported outcomes using these labels or the recognized elements.
- `skipped` indicates a skip. `failure` or `error` indicates a failed attempt. Several ordinary diagnostics describe one attempt, using the first.
- In the [Surefire retry format](https://maven.apache.org/surefire/maven-surefire-plugin/examples/rerun-failing-tests.html#output-flaky-re-run-information-in-test-report-xml), `flakyFailure` and `flakyError` record failures before a pass. `rerunFailure` and `rerunError` record additional failures. The miner retains each retry diagnostic. Ordinary failures or failed reruns take final precedence in mixed cases.

### JSON

Use a UTF-8 array for independent rows. An explicit run ID can link rows in that array. This example earns two points from one recovery and one mixed revision.

```json
[
  {"test":"Index::size", "commit":"cafe001", "run_id":"r1", "attempt":1, "status":"fail", "message":"Timeout after 2s"},
  {"test":"Index::size", "commit":"cafe001", "run_id":"r1", "attempt":2, "status":"pass"},
  {"test":"Index::size", "commit":"cafe001", "run_id":"r2", "status":"error", "message":"Timeout after 5s"}
]
```

- For a single run, use an object with a `tests` array. For multiple runs, use `{"runs":[{"commit":"cafe001","run_id":"r1","tests":[]}]}`. Each run must contain `tests` and cannot contain nested `runs`. Empty arrays are valid. A result row must omit both `tests` and `runs`, even if null. Repeated JSON keys are errors.
- Keep results in the array. A history or run object can have its own `name` and state. Combining `status` or `outcome` with `test`, `test_id` or both `classname` and `name` at that level is ambiguous and rejected.
- Use `test_id` or `test` for the full ID, or `name` with optional `classname`. A nonblank class requires a name. When several forms are present, the full IDs and the ID built from components must agree after trimming. Keep unrelated display labels in other fields.
- Use `status` or `outcome`. Accepted labels are `pass/passed/success`, `fail/failed/failure/error` and `skip/skipped/disabled/notrun`, ignoring case. If both keys are present, their outcomes must agree.
- Failures can carry `type` and `message` strings. An absent, null, empty or whitespace-only `message` falls back to `error`. A nonblank message takes precedence. Each selected diagnostic must be text or null. The selected text and type drive both numbered comparison and clustering.

**Identity across formats.** If different known component sequences make the same ID, analysis stops before grouping. For example, class `A::B` with name `f` collides with class `A` and name `B::f`. The separator inside a component is fine on its own. A full ID supplied alone can match XML by exact spelling. It carries no component boundaries and cannot reveal or resolve a collision.

### Metadata in either format

| Field | Keys and values |
| --- | --- |
| Commit | `commit`, `git_commit`, `git_sha`, `commit_sha`, `github_sha`, `ci_commit_sha`, `sha` or `revision`. Use a string. |
| Run ID | `run_id` or `run`. Integer IDs become strings, including zero. |
| Attempt | `attempt`. Use a non-negative integer or decimal digit string. Zero is valid. A null value inherits. |
| Selected settings | Strings or integers. Integers become strings. Quote version numbers such as `"3.10"` to preserve the exact label. Booleans, decimal numbers, arrays and objects are invalid. |

Metadata keys ignore case and treat dots and hyphens like underscores. IDs are trimmed and compared exactly. Null, blank, `unknown`, `none`, `null`, `n/a` and `-` are missing IDs, ignoring case. Unknown revisions never mix by virtue of being unknown.

Each layer must be internally consistent even when overridden. Equal aliases coalesce and missing IDs inherit. In XML, start with the CLI default, then process each ancestor and the case from outside in. Apply [properties](https://github.com/sembi-oss/junitxml#properties-for-suites-and-cases) before the element's own attributes. In JSON, apply the CLI default, envelope, run and row in that order.

For XML properties, every `value` attribute and all nonblank direct body text participate in the same layer. For example, `<property name="commit" value="">w</property>` supplies `w`, and `value="v"` beside `w` is a conflict. An attempt of `01` agrees with `1`. An explicit blank attempt attribute is invalid. Whitespace-only indentation between tags contributes no value. Prefer one representation per property.

Grouping field names must match `[A-Za-z_][A-Za-z0-9_.-]*`. They are normalized like metadata keys and sorted. Selecting both `job.os` and `JOB-OS` repeats the same field and is an error. Commit, run ID and attempt keys are reserved, as are `runs`, `tests`, `test`, `test_id`, `name`, `classname`, `status`, `outcome`, `message`, `error` and `type`. Values are case sensitive after trimming. A missing or placeholder value inherits. **Every result, including a skip, must resolve all selected fields.** A missing field stops the command with exit 2.

### Repair rejected histories

| Diagnostic or condition | Repair |
| --- | --- |
| Incomplete scan or unreadable file | Restore access or copy the complete export into a readable input directory. |
| Conflicting aliases or repeated properties | For `git.commit="B" git_commit="A"`, check the job revision and keep one correct value. A placeholder beside `B` cannot erase it. |
| Missing grouping field | Label each job at the suite or run level, or use `--variant` with a known setting per input path. Check the spelling of the requested field. |
| Conflicting variant defaults | Supply one consistent default for overlapping inputs. Keep distinct exports in separate files. |
| Duplicate JSON key, disagreeing test IDs or status labels | Export one ID and one outcome per row. Move distinct observations into separate rows. Use valid JSON numbers and UTF-8 text. |
| Mixed JSON containers and results | Use `{"tests":[]}` for one empty run or `{"runs":[{"tests":[]}]}` for a run list. Move each result into the appropriate `tests` array. |
| Misplaced XML tag or conflicting namespace | Move a wrapped failure directly under its case. Export independent cases as siblings. Give result tags the root namespace and use distinct names for extensions. |
| Conflicting test components | Restore the correct class and case name or assign each distinct test a unique, stable ID across all exports and the plan. |
| Conflicting property attribute and body | Check the job metadata and retain a single valid form, such as `<property name="commit">w</property>`. |
| Skip with a retry, or explicit pass with a final failure | Split independent results. For a genuine failed retry, remove the erroneous skip or pass marker. |
| Ambiguous order or conflicting attempt | Give every attempt a number in the same run. If two records with number 1 are genuinely different attempts, number them 1 and 2 in observed order. Correct inconsistent duplicate exports at the source. |

## Read the report

- `summary` counts distinct tests, executions, final outcomes, failed attempts, non-skipped executions missing a commit, candidates and clusters. `comparison` counts tests with non-skipped results, those with at least two such executions on one known commit and variant, and those that actually showed both outcomes. Each count is per test.
- `warnings` flags ambiguous runs. `flaky_tests` shows ranks, `flips`, `recoveries` and the cluster behind each hint. `other_failures` explains exclusions. Passing-only and skipped-only tests contribute to totals.
- With `--expect`, [`expectations`](examples/checked.json) contains `complete`, `counts` for pass, fail, skip and missing, and sorted `comparisons`. Each comparison maps run IDs to final outcomes and has its own `complete` flag. Counts are per planned test execution. A job checking three different tests contributes three slots. Missing slots never inflate observed totals.
- With grouping enabled, [`matrix`](examples/matrix.json) records the selected keys and how many tests were comparable or mixed when pooling the **same final executions** across variants. `disagreements` lists each test and known commit with both outcomes, with final counts for every active variant. `within_variant` is true if the commit scored. Each `flips` entry counts passes and failures only from variants with both outcomes. Recoveries and warnings carry their own `variant`.
- `clusters` inventories **all failed attempts**, ordered by frequency then signature. IDs like `C1` are local to a report. Compare signatures across reports. XML uses the first available diagnostic from the message attribute, direct body text (including text after child elements) and a nested `stackTrace`. Nested console output is ignored.
- [Normalization](flake_miner/signatures.py) removes leading log timestamps such as `[12:00:03]` before selecting the last exception line. A name ending in `Error`, `Exception` or `Failure` must end the line or precede a colon. This keeps `Error details` from replacing a traceback. With no match, the first nonblank line wins. The miner folds case and whitespace, combines the error type with the line and masks common times, paths, IP addresses, IDs and numbers. `HTTP/1.1 503`, `HTTP: 503` and `HTTP=503` share a signature distinct from `HTTP 404`. A duration like `HTTP 503ms` becomes `http <num>ms`. Missing diagnostics share a placeholder.
- A candidate's `clusters` counts all its failures. Its `evidence_clusters` counts failures in recoveries and in runs ending in failure where another run passed on the same known commit and variant, each once. The most frequent supporting signature supplies `cause_cluster` and its keyword hint. Ties use alphabetical signature order. **Suspected causes are hypotheses.** Use the cluster's next check to investigate.

In the [triage example](examples/triage.md), two deadlocks on commit A never coincided with a pass. On B, `Ledger::post` timed out once and passed once. The row shows `C1 0/2, C2 1/1`, so only C2 supports the timing hint. The same [input](examples/triage.xml) shows an ambiguous retry for `Delivery::send`.

Markdown uses visible `\n`, `\r`, `\t` and hexadecimal escapes for control characters. Literal backslashes double. For example, a newline in a run ID appears as `job\n7`, a literal backslash and n as `job\\n7`, and a space as `job 7`. JSON preserves the underlying trimmed values.

## Limits and verification

Use bounded, comparable histories. Parsing keeps each input and result records in memory. Omitted settings, repeated exports in different files or colliding test names can distort counts. Plan checks depend on accurate labels and cover only the named slots. They cannot prove that every job took place independently or that a test is stable. Normalization can merge unrelated messages or split related ones. Review identifiers, selected labels and messages for sensitive content before sharing a report.

Only development tests need pytest. The second command runs the CLI with site packages disabled and compares the example bytes, stderr and exit codes. See [verification](CHANGES.md#verification) and the [GitHub research notes](REFERENCES.md).

```sh
mkdir -p .test-tmp
TMPDIR="$PWD/.test-tmp" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 timeout 20s python3 -B -m pytest -q -p no:cacheprovider
timeout 12s python3 -B -S tests/check_examples.py
```
