# Flake Miner · Round 7

**A complete plan can still rely on a wrong label.** Round 7 rejects ambiguous evidence before scoring and adds `--details` to show which labels came from the command line and which job logs support a hint. The [audit example](examples/audit.md) demonstrates both checks. The default JSON structure, ranking rule, tie breaks and exit precedence are unchanged.

## What carries forward

I read all six previous rounds, including both reviews and repair plans, and continued the existing implementation. The [GitHub research](REFERENCES.md) compares seven projects. These are the decisions that matter for interpreting the new results.

| Earlier work | Decision retained in round 7 |
| --- | --- |
| Round 1 separated final outcomes from failed attempts. | A retry can recover even at an unknown revision. Only a known revision can earn a flip point. |
| Round 2 found six problems with scans, metadata, writes, contradictions, duplicates and signatures. Round 3 fixed them and added coverage, warnings and evidence counts. | Keep the [failure-path tests](tests/test_cli.py) and [accounting checks](tests/test_analysis.py). Count every failed attempt in the inventory. Use only supporting attempts for a hint. |
| Round 4 separated CI configurations before ordering retries. | Keep the [matrix comparison](examples/matrix.md). Pool the same final outcomes as a control. Multiple mixed variants at one commit still earn one point. |
| Round 5 added plans, strict ordering and stream safeguards. | Keep exact run IDs. The [replay](samples/replay/) still shows how `17` can replace `0017` without changing an aggregate. The [plan](plans/replay.json) exposes the substitution. |
| Round 6 showed how an incorrect pass, ID or revision could satisfy a plan. | Validate structure, identity and property values first. Keep findings separate from input errors and incomplete comparisons. |

## Seven review fixes

I replayed the round 6 probes against the round 5 and round 7 implementations on Python 3.13.5 using temporary inputs. For the planned comparisons, the basic control was a pass in `a` and a direct failure in `b` for `T` at `v`. Both implementations produced one flip and exit 1 with `--strict-order --expect plan.json --fail-on-flaky`. The table describes the changes to that control or an isolated probe where indicated.

| Issue and check | Round 5 observation | Round 7 result |
| --- | --- | --- |
| M1 · [Early help and errors](tests/test_output.py) | Appending to a hard link to a two-byte history under the input directory left 1,498 bytes after help and 112 after an invalid format. | Both exited 2 and left exactly two bytes. The [CLI](flake_miner/__main__.py) checks file identity and scans possible directory operands before early writes to regular files. Independent logs still work. |
| M2 · [Hidden outcomes](tests/test_inputs.py) | A wrapped failure, nested case or JSON result containing another result each gave two passes and exit 0. A foreign `flakyError` earned a recovery. | All four exited 2. The [reader](flake_miner/inputs.py) checks placement and namespace throughout the XML tree, including below extensions. JSON results cannot contain `runs` or `tests`. |
| M3 · [Conflicting identity](tests/test_cli.py) | A stale `test` overrode `C::U` and completed the plan. Two different component pairs spelling `A::B::f` earned a flip. | Both exited 2. Full ID aliases must agree with supplied parts. The [analysis](flake_miner/analysis.py) retains known component boundaries across files. An opaque ID alone still matches by exact text. Removing the stale ID leaves `b` missing for `T` and returns 3. |
| M4 · [Property values](tests/test_plan.py) | With body `w`, either an empty `value` or `value="v"` put the failure at inherited revision `v` and triggered the gate. | Absent or blank attributes both preserve `w`. Exit 3 with the plan, 0 without it. Conflicting `v` and `w` return 2 either way. Attributes on the case can still override a valid property layer. |
| M5 · [Numbered diagnostics](tests/test_analysis.py) | Blank messages hid different `error` strings at attempt 1. The result was one `<no diagnostic>` cluster and exit 1. | The reader selects the first usable text once. The differing exports conflict and exit 2. Two different attempt numbers can still contribute two failures to one cluster and one recovery. |
| M6 · [Exception selection](tests/test_pytest_export.py) | Two exceptions followed by `Error details` shared one signature and an Unknown hint. | Both candidates still score, now with distinct timeout and deadlock signatures. An exception name needs a colon or end of line. Bare, qualified, timestamped and chained exceptions remain covered. |
| M7 · [Literal identifiers](tests/test_plan.py) | A missing run with a newline and an observed run with a space looked identical in Markdown. | The plan still exits 3. [Markdown](flake_miner/markdown.py) shows `job\n7`, `job 7` and literal `job\\n7` separately. The same escaping covers controls, variants and retry labels. JSON keeps the original trimmed strings. |

The [repair guide](README.md#repair-rejected-histories) describes how to update exports. Three additional edge cases turned up during verification.

- [Joined short options](https://docs.python.org/3.13/library/argparse.html#option-value-syntax) such as `-hoFILE` can trigger help before the output option runs. The guard includes the attached path. It cannot undo truncation by a shell.
- A JSON envelope or run can itself resemble a failed test next to an empty or passing `tests` array. An explicit test identity together with an outcome at that level is now an error. A job name and status alone remain valid metadata.
- [ElementTree child tails](https://docs.python.org/3.13/library/xml.etree.elementtree.html#xml.etree.ElementTree.Element.tail) can hold direct diagnostic text after a nested log. The reader includes that text and excludes the log. Different numbered attempts can share a normalized signature, while different direct text at the same number now conflicts.

The [signature tests](tests/test_signatures.py) also check near misses. `clock wait timed out` suggests Timing and `lock wait timed out` suggests Concurrency. Explicit 503 labels with a version, colon or equals sign share one service hint. A duration such as `503ms` is masked even after `HTTP`. All causes remain hypotheses.

## What the defaults change

I kept the [four executions](samples/audit/), [plan](plans/audit.json), strict ordering and gate fixed. Only the two fallback arguments varied. Run the following command with each pair from the table, or run the [parameterized check](tests/test_details.py).

```sh
timeout 5s python3 -B -S -m flake_miner samples/audit --commit demo-3 --variant linux \
  --strict-order --expect plans/audit.json --details --fail-on-flaky -f json
```

Every run of the command found one pass, three final failures and four failed attempts. The inventory always held two deadlocks (C1) and two timeouts (C2). Support counts below are failed attempts. The score counts mixed commits and recovered executions.

| `--commit` | `--variant` | Missing from plan | Matched slots using defaults | C1 / C2 support | Score | Hint | Exit |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: |
| `demo-3` | `linux` | None | 2 | 1 / 2 | 2 | Timing | 1 |
| `demo-3` | `windows` | `job-b` | 1 | 0 / 2 | 2 | Timing | 3 |
| `-` | `linux` | `job-a` | 1 | 1 / 1 | 2 | Concurrency | 3 |
| `-` | `windows` | `job-a` and `job-b` | 0 | 0 / 1 | 1 | Timing | 3 |

**The robust observation is the recovery in `job-c`.** Its [XML](samples/audit/jobs.xml) gives both labels. Its timeout contributes once even when the recovery also supplies the pass for a flip. The [JSON](samples/audit/more.json) supplies the commit for `job-b` but leaves its variant open. With no revision for `job-a`, the third row ties on supporting counts. Alphabetical signature order picks the deadlock. That change gives no new evidence for a locking problem. In the final row the recovery is the sole basis for ranking.

**The aggregates lose job identity.** A [separate test](tests/test_details.py) swaps only the timeout and deadlock between two failing runs alongside a passing run. The default reports agree. With `--details` the cluster assignments switch jobs. Across the examples, summing named and unattributed support by test and cluster reproduces `evidence_clusters`. Removing `details` recovers the default JSON. The extra view adds no raw logs.

## Verification

- **468 pytest cases passed** on Python 3.10.22 and 3.13.5 with pytest 9.2.0. The suite retains the round 5 cases, with intentional updates for escaped text. Ruff checks passed. The runtime remains standard-library only.
- Python 3.10.22, 3.12.16 and 3.13.5 matched **nine reports** byte for byte with site packages disabled. All seven earlier files still match round 5. The [checker](tests/check_examples.py) verifies stderr and all four exits independently of the bytes.
- The [producer tests](tests/test_pytest_export.py) export real pytest XML from small synthetic jobs. With one file withheld, two of four planned results were missing and the advisory command returned 3. With both present, the two distinct supporting failures mapped to job `b`. All four planned results used the default revision.
- The [matrix](tests/test_matrix.py) and [plan](tests/test_plan.py) checks retain independent calculations for 81 outcome combinations and 16 pairs of observed or absent jobs. Reversing files while keeping each file's defaults attached preserves valid reports. Reordering unnumbered attempts *inside* a run can change the outcome.
- I parsed the three [README](README.md) data examples and checked the six commands using the samples. The XML yielded one failure, the JSON history scored 2 and the plan matched [the replay roster](plans/replay.json).

```sh
mkdir -p .test-tmp
TMPDIR="$PWD/.test-tmp" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  timeout 20s python3 -B -m pytest -q -p no:cacheprovider
timeout 12s python3 -B -S tests/check_examples.py
```

These are controlled examples. They establish neither production accuracy nor a safe threshold for blocking CI. Check the selected fields, defaulted matches and original logs on a representative project export before enabling a gate.
