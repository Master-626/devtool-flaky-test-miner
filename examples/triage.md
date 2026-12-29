# Flaky test report

**2 flaky candidates** among 3 tests. Across 6 executions, 2 passed, 4 failed and 0 skipped.

5 failed attempts in 4 failure clusters. Suspected causes are hypotheses. P/F/S counts final passes, failures and skips.

**1 of 3** tests with non-skipped results had at least two executions on a known commit. 1 test showed both outcomes on the same commit.

**Missing commit** for 1 non-skipped execution. Only retry evidence can be used in these cases.

## Ambiguous XML runs

Cases across XML suites were grouped in document order. Reordering them can change the score. Give independent jobs distinct run IDs.

- `Delivery::send` at unknown commit (2 cases)

## Ranked candidates

Score one point per mixed commit and one per recovered run. Only recoveries and failures on mixed commits support the hint. Each fraction shows supporting failures over all failures for that test and cluster.

| Rank | Test | Score | Final P/F/S | Mixed commits (P/F) | Retry passes | Supporting / all failures | Suspected cause |
| ---: | --- | ---: | ---: | --- | --- | --- | --- |
| 1 | `Ledger::post` | 1 | 1/3/0 | `B` (1/1) | 0 | C1 0/2, C2 1/1 | Timing (C2) |
| 2 | `Delivery::send` | 1 | 1/0/0 | — | 1 (unlabeled run) | C4 1/1 | Network or service (C4) |

## Other failing tests

| Test | Final P/F/S | Reason excluded |
| --- | ---: | --- |
| `Catalog::find` | 0/1/0 | No pass observed |

## Failure clusters

| ID | Attempts | Normalized signature | Affected tests | Suspected cause | Next check |
| --- | ---: | --- | --- | --- | --- |
| C1 | 2 | `exception: deadlock` | `Ledger::post` × 2 | Concurrency | Replay with one worker and inspect lock ordering. |
| C2 | 1 | `exception: timeout` | `Ledger::post` × 1 | Timing | Check readiness signals and compare latency with the timeout. |
| C3 | 1 | `http 404` | `Catalog::find` × 1 | Unknown | Compare complete logs and runner settings for the affected attempts. |
| C4 | 1 | `http 503` | `Delivery::send` × 1 | Network or service | Check dependency readiness and correlate service logs. |
