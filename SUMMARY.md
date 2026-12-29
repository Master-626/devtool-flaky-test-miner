# Flake Miner · Round 7 delivery

The [CLI](flake_miner/__main__.py) reads local JUnit XML and JSON histories using Python 3.10+ and the standard library. It ranks same-commit disagreements and retry passes, clusters failed attempts and suggests checks for each suspected cause. Run `python3 -m flake_miner fixtures` for Markdown or add `-f json`.

All seven round 6 findings are addressed. The [change log](CHANGES.md) records the before-and-after probes, additional edge cases and an experiment varying job labels. The [README](README.md) covers inputs, repairs, CI decisions and the new `--details` option. [Research notes](REFERENCES.md) compare seven open-source projects and link to their documentation.

## Key conclusions

- **Validate the history before trusting a clean result.** A wrapped XML failure previously produced two passes and a complete plan. The revised reader returns exit 2. A correctly placed failure still produces a flip. The [stream checks](tests/test_output.py) also preserved input bytes when early help or diagnostics targeted a hard link to a nested report.
- **Final outcomes can hide retries.** The [main sample](examples/report.md) ranks 3 of 7 tests across 16 executions. Ten failed attempts form four clusters. `Lease::refresh` passed all three executions but needed two recoveries.
- **Check the comparison and the labels.** Matching OS and Python reduces the [matrix](examples/matrix.md) from four candidates to two. In the [audit example](examples/audit.json), two of three planned executions rely on fallback labels. Varying those defaults changes the score or hint with the same four executions. Only the recovery in `job-c` supports the ranking in every scenario.

**Verification** covered 468 passing pytest cases on both Python 3.10.22 and 3.13.5. Python 3.10, 3.12 and 3.13 reproduced all nine [saved reports](examples/) byte for byte and exercised all four exit codes with site packages disabled. Ruff checks passed. The fixtures and pytest jobs are synthetic. Production accuracy remains unmeasured.

## Recommended next actions

1. Build the comparison plan from the CI schedule. Embed the revision and stable configuration labels, assign distinct run IDs and number retries.
2. Run `--strict-order --expect PLAN.json --details` in advisory mode on representative history. Resolve missing jobs, skips and questionable defaults. Trace each leading cluster to the named logs and compare against passing jobs. Treat every proposed cause as a hypothesis.
3. Enable `--fail-on-flaky` once those checks support blocking decisions. Use `-o` for saved reports and check the [exit code](README.md#cli-and-exit-codes) before consuming them.
