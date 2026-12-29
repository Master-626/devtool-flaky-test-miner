"""Compare status, diagnostics and bytes from the installed interpreter, without pytest."""

import subprocess
import sys
from pathlib import Path


def run(args):
    return subprocess.run(
        [sys.executable, "-B", "-S", "-m", "flake_miner", *args],
        capture_output=True, timeout=5, check=False,
    )


def check():
    matrix = ["samples/matrix", "--group-by", "os", "--group-by", "python"]
    checked = [*matrix, "--strict-order", "--expect", "plans/matrix.json", "--fail-on-flaky"]
    audit = ["samples/audit", "--commit", "demo-3", "--variant", "linux", "--strict-order",
             "--expect", "plans/audit.json", "--details", "--fail-on-flaky"]
    cases = [
        ("report", ["fixtures"], 0),
        ("triage", ["examples/triage.xml"], 0),
        ("matrix", matrix, 0),
        ("checked", checked, 3),
        ("audit", audit, 1),
    ]
    count = 0
    for name, args, status in cases:
        for fmt in (("md",) if name == "triage" else ("md", "json")):
            path = Path("examples") / f"{name}.{fmt}"
            proc = run([*args, "-f", fmt])
            if proc.returncode != status or proc.stderr:
                raise SystemExit(f"{path} expected exit {status}, got {proc.returncode} and {proc.stderr!r}")
            if proc.stdout != path.read_bytes():
                raise SystemExit(f"{path} differs from CLI output")
            count += 1
    bad = run(["samples/audit", "--group-by", "variant"])
    if bad.returncode != 2 or bad.stdout or b"missing grouping field" not in bad.stderr:
        raise SystemExit("Unexpected result for missing embedded variant")
    print(f"Python {sys.version.split()[0]} matched {count} reports and all four exit codes")


if __name__ == "__main__":
    check()
