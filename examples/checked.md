# Flaky test report

**2 flaky candidates** among 4 tests. Across 13 executions, 5 passed, 7 failed and 1 skipped.

8 failed attempts in 5 failure clusters. Suspected causes are hypotheses. P/F/S counts final passes, failures and skips.

**Grouped by `os`, `python`.** One combination of these settings defines a variant. Retries stay within a variant.

| Same-commit comparison | Tests with repeats | Tests with both outcomes |
| --- | ---: | ---: |
| Within a variant | 3 of 4 | 2 |
| All variants pooled | 4 of 4 | 4 |

Both rows use the same non-skipped final outcomes. Only the first row counts toward flips.

## Planned comparisons

**Plan incomplete.** 5 of 8 expected test executions ran. 1 skipped, 2 missing. The ranking covers the entire input history.

Check missing exports, commit and job labels, and skip conditions before using the verdict.

| Test | Commit | Variant | Final outcome by expected run | Complete |
| --- | --- | --- | --- | --- |
| `Cache::ready` | `demo-1` | `os=linux` `python=3.11` | `job-a` fail, `job-c` pass | yes |
| `Lease::renew` | `demo-1` | `os=linux` `python=3.11` | `job-a` pass, `job-c` fail | yes |
| `Lease::renew` | `demo-1` | `os=windows` `python=3.11` | `job-b` skip, `job-d` missing | no |
| `Runtime::encode` | `demo-1` | `os=linux` `python=3.11` | `job-a` pass, `job-c` missing | no |

## Ranked candidates

Score one point per mixed commit and one per recovered run. Mixed P/F includes only variants with both outcomes at that commit. Failures in those variants and in recovered runs support the hint. Each fraction shows supporting failures over all failures for that test and cluster.

| Rank | Test | Score | Final P/F/S | Mixed commits (P/F) | Retry passes | Supporting / all failures | Suspected cause |
| ---: | --- | ---: | ---: | --- | --- | --- | --- |
| 1 | `Lease::renew` | 2 | 1/1/1 | `demo-1` (1/1) | 1 (`job-a` @ `demo-1` `os=linux` `python=3.11`) | C2 2/2 | Network or service (C2) |
| 2 | `Cache::ready` | 1 | 1/3/0 | `demo-1` (1/1) | 0 | C1 0/2, C4 1/1 | Timing (C4) |

## Same-commit disagreements by variant

Bold P/F counts show where both outcomes occurred. When outcomes differ only across variants, repeat each job at this commit to check whether the difference persists.

| Test | Commit | Flip point | Final P/F by variant |
| --- | --- | ---: | --- |
| `Cache::ready` | `demo-1` | 1 | `os=linux` `python=3.11` **1/1** · `os=windows` `python=3.11` 0/2 |
| `Lease::renew` | `demo-1` | 1 | `os=linux` `python=3.11` **1/1** |
| `Path::join` | `demo-1` | 0 | `os=linux` `python=3.11` 2/0 · `os=windows` `python=3.11` 0/2 |
| `Runtime::encode` | `demo-1` | 0 | `os=linux` `python=3.11` 1/0 · `os=linux` `python=3.12` 0/1 |

## Other failing tests

| Test | Final P/F/S | Reason excluded |
| --- | ---: | --- |
| `Path::join` | 2/2/0 | Same-commit disagreement only across variants |
| `Runtime::encode` | 1/1/0 | Same-commit disagreement only across variants |

## Failure clusters

| ID | Attempts | Normalized signature | Affected tests | Suspected cause | Next check |
| --- | ---: | --- | --- | --- | --- |
| C1 | 2 | `deadlock` | `Cache::ready` × 2 | Concurrency | Replay with one worker and inspect lock ordering. |
| C2 | 2 | `http 503` | `Lease::renew` × 2 | Network or service | Check dependency readiness and correlate service logs. |
| C3 | 2 | `separator mismatch` | `Path::join` × 2 | Unexpected value | Compare inputs, ordering and random seeds between runs. |
| C4 | 1 | `timeout after <num>s` | `Cache::ready` × 1 | Timing | Check readiness signals and compare latency with the timeout. |
| C5 | 1 | `unsupported encoding` | `Runtime::encode` × 1 | Unknown | Compare complete logs and runner settings for the affected attempts. |
