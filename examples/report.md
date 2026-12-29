# Flaky test report

**3 flaky candidates** among 7 tests. Across 16 executions, 9 passed, 6 failed and 1 skipped.

10 failed attempts in 4 failure clusters. Suspected causes are hypotheses. P/F/S counts final passes, failures and skips.

**5 of 6** tests with non-skipped results had at least two executions on a known commit. 2 tests showed both outcomes on the same commit.

**Missing commit** for 1 non-skipped execution. Only retry evidence can be used in these cases.

## Ranked candidates

Score one point per mixed commit and one per recovered run. Only recoveries and failures on mixed commits support the hint. Each fraction shows supporting failures over all failures for that test and cluster.

| Rank | Test | Score | Final P/F/S | Mixed commits (P/F) | Retry passes | Supporting / all failures | Suspected cause |
| ---: | --- | ---: | ---: | --- | --- | --- | --- |
| 1 | `Index::visible[large]` | 3 | 2/2/0 | `cafe001` (1/1), `cafe002` (1/1) | 1 (`build-04` @ `cafe002`) | C1 3/3 | Timing (C1) |
| 2 | `Lease::refresh` | 2 | 3/0/0 | — | 2 (`build-05`, `build-01` @ `cafe001`) | C3 2/2 | Network or service (C3) |
| 3 | `Search::suggest` | 1 | 1/1/0 | `cafe001` (1/1) | 0 | C1 1/1 | Timing (C1) |

## Other failing tests

| Test | Final P/F/S | Reason excluded |
| --- | ---: | --- |
| `Index::size` | 1/1/0 | No comparable pass and failure |
| `Token::expiry` | 0/2/0 | No pass observed |

## Failure clusters

| ID | Attempts | Normalized signature | Affected tests | Suspected cause | Next check |
| --- | ---: | --- | --- | --- | --- |
| C1 | 4 | `timeouterror: index not ready after <num>s` | `Index::visible[large]` × 3, `Search::suggest` × 1 | Timing | Check readiness signals and compare latency with the timeout. |
| C2 | 3 | `assertionerror: expected expired token` | `Token::expiry` × 3 | Unexpected value | Compare inputs, ordering and random seeds between runs. |
| C3 | 2 | `connectionerror: connection refused by <ip>:<num>` | `Lease::refresh` × 2 | Network or service | Check dependency readiness and correlate service logs. |
| C4 | 1 | `expected nonempty index` | `Index::size` × 1 | Unexpected value | Compare inputs, ordering and random seeds between runs. |
