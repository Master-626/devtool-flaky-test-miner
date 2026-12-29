# Flaky test report

**1 flaky candidate** among 1 test. Across 4 executions, 1 passed, 3 failed and 0 skipped.

4 failed attempts in 2 failure clusters. Suspected causes are hypotheses. P/F/S counts final passes, failures and skips.

**Grouped by `variant`.** One combination of these settings defines a variant. Retries stay within a variant.

| Same-commit comparison | Tests with repeats | Tests with both outcomes |
| --- | ---: | ---: |
| Within a variant | 1 of 1 | 1 |
| All variants pooled | 1 of 1 | 1 |

Both rows use the same non-skipped final outcomes. Only the first row counts toward flips.

## Planned comparisons

**Plan complete.** 3 of 3 expected test executions ran. 0 skipped, 0 missing. The ranking covers the entire input history.

| Test | Commit | Variant | Final outcome by expected run | Complete |
| --- | --- | --- | --- | --- |
| `Store::open` | `demo-3` | `variant=linux` | `job-a` fail, `job-b` fail, `job-c` pass | yes |

### Planned runs using defaults

**2** planned executions used command-line labels. 1 used the default commit and 1 used the default variant. A run can use both. Check these labels against the job configuration.

| Test | Commit | Variant | Run | Defaulted fields |
| --- | --- | --- | --- | --- |
| `Store::open` | `demo-3` | `variant=linux` | `job-a` | commit |
| `Store::open` | `demo-3` | `variant=linux` | `job-b` | variant |

## Ranked candidates

Score one point per mixed commit and one per recovered run. Mixed P/F includes only variants with both outcomes at that commit. Failures in those variants and in recovered runs support the hint. Each fraction shows supporting failures over all failures for that test and cluster.

| Rank | Test | Score | Final P/F/S | Mixed commits (P/F) | Retry passes | Supporting / all failures | Suspected cause |
| ---: | --- | ---: | ---: | --- | --- | --- | --- |
| 1 | `Store::open` | 2 | 1/3/0 | `demo-3` (1/2) | 1 (`job-c` @ `demo-3` `variant=linux`) | C1 1/2, C2 2/2 | Timing (C2) |

## Supporting failures by run

Each count is a failed attempt. A retry pass can also supply the pass for a mixed commit.

| Test | Commit | Variant | Run | Evidence | Clusters |
| --- | --- | --- | --- | --- | --- |
| `Store::open` | `demo-3` | `variant=linux` | `job-a` | Mixed commit, final failure | C2 × 1 |
| `Store::open` | `demo-3` | `variant=linux` | `job-b` | Mixed commit, final failure | C1 × 1 |
| `Store::open` | `demo-3` | `variant=linux` | `job-c` | Retry pass | C2 × 1 |

## Same-commit disagreements by variant

Bold P/F counts show where both outcomes occurred. When outcomes differ only across variants, repeat each job at this commit to check whether the difference persists.

| Test | Commit | Flip point | Final P/F by variant |
| --- | --- | ---: | --- |
| `Store::open` | `demo-3` | 1 | `variant=linux` **1/2** · `variant=windows` 0/1 |

## Failure clusters

| ID | Attempts | Normalized signature | Affected tests | Suspected cause | Next check |
| --- | ---: | --- | --- | --- | --- |
| C1 | 2 | `runtimeerror: deadlock` | `Store::open` × 2 | Concurrency | Replay with one worker and inspect lock ordering. |
| C2 | 2 | `timeouterror: slow` | `Store::open` × 2 | Timing | Check readiness signals and compare latency with the timeout. |
