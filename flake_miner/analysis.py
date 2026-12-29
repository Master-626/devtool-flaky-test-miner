"""Summarise final results by revision and failed attempts by signature."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from .inputs import Plan, Result, Variant, group_fields
from .signatures import hypothesis


def _ambiguous_xml_run(records: list[Result]) -> bool:
    first = records[0]
    return (first.xml_suite is not None and first.run_id is None and first.attempt is None
            and any(row.xml_suite is not first.xml_suite for row in records))


def _context(row: Result) -> str:
    if not row.variant:
        return row.test
    fields = ", ".join(f"{key}={value!r}" for key, value in row.variant)
    return f"{row.test} ({fields})"


def _ordered(records: list[Result]) -> list[Result]:
    """Use source order only inside one report. Never guess order across files."""
    first = records[0]
    if all(r.attempt is None for r in records):
        if any(r.scope is not first.scope for r in records):
            raise ValueError(f"{_context(first)}: run {first.run_id} spans reports or groups, supply attempt numbers")
        return records

    numbered = {}
    for row in records:
        if row.attempt is None:
            raise ValueError(f"{_context(first)}: cannot mix numbered and unnumbered attempts")
        # Result equality includes the original diagnostic pairs, excluding source tokens.
        if numbered.setdefault(row.attempt, row) != row:
            run = first.run_id or "(unlabeled)"
            raise ValueError(f"{_context(first)}: run {run} has conflicting results for attempt {row.attempt}")
    return [numbered[i] for i in sorted(numbered)]


@dataclass
class _Outcomes:
    """Non-skipped executions of one test, commit and variant."""

    passed: int = 0
    failed: int = 0
    terminal_failures: Counter = field(default_factory=Counter)

    @property
    def mixed(self) -> bool:
        return self.passed > 0 and self.failed > 0


@dataclass
class _Comparison:
    """Compare a test's final outcomes both within variants and pooled."""

    test: str
    grouped: bool
    comparable: bool = False
    pooled_comparable: bool = False
    flips: list = field(default_factory=list)
    disagreements: list = field(default_factory=list)
    supporting: Counter = field(default_factory=Counter)

    def add_commit(self, commit: str, groups: dict[Variant, _Outcomes]) -> None:
        passed = sum(g.passed for g in groups.values())
        failed = sum(g.failed for g in groups.values())
        if passed + failed < 2:
            return
        self.pooled_comparable = True
        if any(g.passed + g.failed >= 2 for g in groups.values()):
            self.comparable = True
        if not passed or not failed:
            return

        mixed = [g for g in groups.values() if g.mixed]
        if mixed:
            # A larger job matrix must not multiply the points for one commit.
            self.flips.append({
                "commit": commit,
                "passed": sum(g.passed for g in mixed),
                "failed": sum(g.failed for g in mixed),
            })
            for group in mixed:
                self.supporting.update(group.terminal_failures)
        if self.grouped:
            self.disagreements.append({
                "test": self.test, "commit": commit, "within_variant": bool(mixed),
                "variants": [
                    {"variant": dict(key), "passed": g.passed, "failed": g.failed}
                    for key, g in sorted(groups.items())
                ],
            })


@dataclass
class _History:
    final: Counter = field(default_factory=Counter)
    missing_commit: int = 0
    revisions: dict[str, dict[Variant, _Outcomes]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(_Outcomes))
    )
    failures: Counter = field(default_factory=Counter)
    recoveries: list = field(default_factory=list)
    recovery_failures: Counter = field(default_factory=Counter)

    def record(self, records: list[Result], strict_order: bool, trace=None) -> str:
        """Reduce a run once, returning the very same outcome used in the ranking."""
        active = [r for r in _ordered(records) if r.status != "skip"]
        if not active:
            self.final["skip"] += 1
            return "skip"
        last = active[-1]
        if strict_order and last.attempt is None and any(r.status != last.status for r in active):
            run = last.run_id or "(unlabeled)"
            raise ValueError(
                f"{_context(last)}: run {run} has mixed results in document order. "
                "Supply attempt numbers for retries or distinct run IDs for independent jobs."
            )
        self.final[last.status] += 1
        failed = [sig for row in active for sig in row.failures]
        self.failures.update(failed)
        if trace is not None and failed:
            # No file-local scope tokens in the trace. Pool unnamed runs only
            # within the same test, revision, selected settings and outcome.
            key = (last.test, last.commit or "", last.variant, last.run_id or "", last.status)
            trace[key].update(failed)
        if last.commit is None:
            self.missing_commit += 1
        else:
            group = self.revisions[last.commit][last.variant]
            if last.status == "pass":
                group.passed += 1
            else:
                group.failed += 1
                group.terminal_failures.update(failed)
        if last.status == "pass" and failed:
            self.recovery_failures.update(failed)
            recovery = {"commit": last.commit, "run_id": last.run_id, "failed_attempts": len(failed)}
            if last.variant:
                recovery["variant"] = dict(last.variant)
            self.recoveries.append(recovery)
        return last.status

    def counts(self):
        return {
            "passed": self.final["pass"],
            "failed": self.final["fail"],
            "skipped": self.final["skip"],
            "failed_attempts": self.failures.total(),
        }

    def compare(self, test: str, grouped: bool) -> _Comparison:
        # Recovered runs and final failures are disjoint, even on a mixed commit.
        result = _Comparison(test, grouped, supporting=self.recovery_failures.copy())
        for commit, groups in sorted(self.revisions.items()):
            result.add_commit(commit, groups)
        return result


def _variant_key(item):
    return tuple(item.get("variant", {}).items())


def _clusters(histories):
    members = defaultdict(dict)
    for test in sorted(histories):
        for sig, count in histories[test].failures.items():
            members[sig][test] = count

    result = {}
    for sig in sorted(members, key=lambda s: (-sum(members[s].values()), s)):
        cause, check = hypothesis(sig)
        result[sig] = {
            "id": f"C{len(result) + 1}",
            "signature": sig,
            "failed_attempts": sum(members[sig].values()),
            "tests": members[sig],
            "suspected_cause": cause,
            "next_check": check,
        }
    return result


def _by_frequency(counts):
    return sorted(counts, key=lambda sig: (-counts[sig], sig))


def _check_plan(plan: Plan, observed: dict) -> dict:
    """Reconcile each planned test execution, including wholly absent tests."""
    counts = dict.fromkeys(("pass", "fail", "skip", "missing"), 0)
    comparisons = []
    for key, ids in sorted(plan.items()):
        test, commit, variant = key
        runs = {run: observed.get((*key, run), "missing") for run in ids}
        for status in runs.values():
            counts[status] += 1
        comparisons.append({
            "test": test, "commit": commit, "variant": dict(variant), "runs": runs,
            "complete": all(s in ("pass", "fail") for s in runs.values()),
        })
    return {"complete": all(row["complete"] for row in comparisons),
            "counts": counts, "comparisons": comparisons}


def _supporting_runs(trace, histories, clusters):
    """Project failed attempts onto the same mixed groups used for ranking."""
    runs = []
    for (test, commit, variant, run, final), counts in sorted(trace.items()):
        if final == "fail" and (not commit or not histories[test].revisions[commit][variant].mixed):
            continue
        runs.append({
            "test": test, "commit": commit or None, "variant": dict(variant), "run_id": run or None,
            "basis": "retry_pass" if final == "pass" else "mixed_failure",
            "clusters": {clusters[s]["id"]: counts[s] for s in _by_frequency(counts)},
        })
    return runs


def _planned_defaults(plan, sources):
    counts = {"any": 0, "commit": 0, "variant": 0}
    slots = []
    for key, ids in sorted(plan.items()):
        test, commit, variant = key
        for run in ids:
            fields = sources.get((*key, run))
            if fields:
                counts["any"] += 1
                for name in fields:
                    counts[name] += 1
                slots.append({"test": test, "commit": commit, "variant": dict(variant),
                              "run_id": run, "fields": sorted(fields)})
    return {"counts": counts, "slots": slots}


def analyze(results: Iterable[Result], *, group_by: Iterable[str] | None = None,
            strict_order: bool = False, plan: Plan | None = None, details: bool = False) -> dict:
    """Infer grouping from results, or supply it explicitly even for an empty history."""
    if group_by is not None:
        group_by = group_fields(group_by)
    runs = defaultdict(list)
    known_components = {}
    for row in results:
        if row._components is not None:
            previous = known_components.setdefault(row.test, row._components)
            if previous != row._components:
                raise ValueError(f"{row.test!r}: conflicting test components "
                                 f"{previous!r} and {row._components!r}")
        fields = tuple(key for key, _ in row.variant)
        if group_by is None:
            group_by = fields
        elif fields != group_by:
            raise ValueError(f"{row.test}: inconsistent grouping fields across reports")
        runs[row.test, row.commit, row.variant, row.run_id or row.scope].append(row)
    histories = defaultdict(_History)
    warnings = []
    observed = {}
    trace = defaultdict(Counter) if details else None
    sources = {}
    for key, records in runs.items():
        test, commit, variant, _ = key
        final = histories[test].record(records, strict_order, trace)
        if plan is not None and key[:3] in plan and records[0].run_id is not None:
            observed[key] = final
            if details and final != "skip":
                # Collect across all active records, including equal duplicates.
                # The order of files must not determine the reported origin.
                sources[key] = {k for r in records if r.status != "skip" for k in r._default_fields}
        if _ambiguous_xml_run(records):
            warning = {
                "code": "ambiguous_xml_run", "test": test, "commit": commit, "cases": len(records),
                "message": "Cases across XML suites were grouped in document order. "
                           "Reordering them can change the score. Give independent jobs distinct run IDs.",
            }
            if variant:
                warning["variant"] = dict(variant)
            warnings.append(warning)
    warnings.sort(key=lambda w: (w["test"], w["commit"] or "", _variant_key(w), w["cases"]))

    clusters = _clusters(histories)
    totals = Counter()
    ranked, other, disagreements = [], [], []
    for test, history in sorted(histories.items()):
        counts = history.counts()
        totals.update(counts)
        totals["missing_commit"] += history.missing_commit
        if counts["passed"] or counts["failed"]:
            totals["active_tests"] += 1
        comparison = history.compare(test, bool(group_by))
        totals["comparable_tests"] += comparison.comparable
        totals["pooled_comparable_tests"] += comparison.pooled_comparable
        totals["pooled_mixed_tests"] += bool(comparison.disagreements)
        disagreements.extend(comparison.disagreements)
        if not history.failures:
            continue
        flips, supporting = comparison.flips, comparison.supporting
        recoveries = sorted(history.recoveries, key=lambda r: (
            r["commit"] or "", _variant_key(r), r["run_id"] or "", r["failed_attempts"]
        ))
        if not flips and not recoveries:
            reason = "No comparable pass and failure" if counts["passed"] else "No pass observed"
            if comparison.disagreements:
                reason = "Same-commit disagreement only across variants"
            other.append({"test": test, **counts, "reason": reason})
            continue
        signatures = _by_frequency(history.failures)
        evidence = _by_frequency(supporting)
        lead = clusters[evidence[0]]
        ranked.append({
            "test": test,
            "score": len(flips) + len(recoveries),
            **counts,
            "flips": flips,
            "retry_passes": len(recoveries),
            "recoveries": recoveries,
            "clusters": {clusters[s]["id"]: history.failures[s] for s in signatures},
            "evidence_clusters": {clusters[s]["id"]: supporting[s] for s in evidence},
            "cause_cluster": lead["id"],
            "suspected_cause": lead["suspected_cause"],
        })

    ranked.sort(key=lambda entry: (-entry["score"], -len(entry["flips"]), entry["test"]))
    for rank, entry in enumerate(ranked, 1):
        entry["rank"] = rank
    report = {
        "summary": {
            "tests": len(histories),
            "executions": totals["passed"] + totals["failed"] + totals["skipped"],
            "passed": totals["passed"],
            "failed": totals["failed"],
            "skipped": totals["skipped"],
            "failed_attempts": totals["failed_attempts"],
            "missing_commit": totals["missing_commit"],
            "flaky_tests": len(ranked),
            "clusters": len(clusters),
        },
        "comparison": {
            "active_tests": totals["active_tests"],
            "comparable_tests": totals["comparable_tests"],
            "mixed_tests": sum(bool(entry["flips"]) for entry in ranked),
        },
        "warnings": warnings,
        "flaky_tests": ranked,
        "other_failures": other,
        "clusters": list(clusters.values()),
    }
    if group_by:
        report["matrix"] = {
            "group_by": list(group_by),
            "pooled_comparable_tests": totals["pooled_comparable_tests"],
            "pooled_mixed_tests": totals["pooled_mixed_tests"],
            "disagreements": disagreements,
        }
    if plan is not None:
        report["expectations"] = _check_plan(plan, observed)
    if details:
        report["details"] = {"supporting_runs": _supporting_runs(trace, histories, clusters)}
        if plan is not None:
            report["details"]["planned_defaults"] = _planned_defaults(plan, sources)
    return report
