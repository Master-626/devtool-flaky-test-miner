"""Command-line interface for saved test histories."""

import argparse
import io
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from .analysis import analyze
from .inputs import commit_default, read_plan, read_report, variant_default
from .markdown import markdown


def _discover(root: Path) -> list[Path]:
    """Finish scanning a directory or raise. A partial tree can change the verdict."""
    try:
        mode = root.stat().st_mode
    except FileNotFoundError as exc:
        raise ValueError(f"{root}: input file or directory not found") from exc
    if stat.S_ISREG(mode):
        return [root]
    if not stat.S_ISDIR(mode):
        raise ValueError(f"{root}: expected a regular file or directory")

    pending = [root]
    files = []
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = directory / entry.name
                    try:
                        mode = entry.stat(follow_symlinks=False).st_mode
                    except OSError as exc:
                        raise ValueError(f"cannot inspect {path}: {exc}") from exc
                    if stat.S_ISDIR(mode):
                        pending.append(path)
                    elif stat.S_ISREG(mode) and path.suffix.lower() in (".xml", ".json"):
                        files.append(path)
        except OSError as exc:
            raise ValueError(f"cannot scan {directory}: {exc}") from exc
    return sorted(files)


def _output_path(value: str) -> Path:
    # Check the original spelling before Path removes a trailing slash or dot.
    if os.path.basename(value) in ("", ".", ".."):
        raise argparse.ArgumentTypeError("output must end with a filename")
    path = Path(value)
    try:
        return path.parent.resolve(strict=True) / path.name
    except (OSError, RuntimeError) as exc:
        raise argparse.ArgumentTypeError(f"cannot write {path}: {exc}") from exc


def _check_destination(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"{path}: output cannot be a symlink")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path}: expected a regular file in an existing directory")
    return info


def _per_path(values, size, flag):
    if len(values) > 1 and len(values) != size:
        raise ValueError(f"supply one {flag} for all inputs or one per input path")
    return values if len(values) > 1 else (values or [None]) * size


def _reports(args, destination, plan_file):
    commits = _per_path(args.commit, len(args.paths), "--commit")
    variants = _per_path(args.variant, len(args.paths), "--variant")
    seen = {}
    for path, default, label in zip(args.paths, commits, variants):
        commit = commit_default(default)
        variant = variant_default(label) if label is not None else None
        files = _discover(path)
        if not files:
            raise ValueError(f"{path}: no XML or JSON reports found")
        has_report = False
        for file in files:
            info = file.stat()
            if plan_file and os.path.samestat(info, plan_file):
                if file == path:
                    raise ValueError(f"{file.name}: the comparison plan cannot also be an input report")
                continue
            has_report = True
            if destination and os.path.samestat(info, destination):
                raise ValueError("output would overwrite an input report")
            key = (info.st_dev, info.st_ino) if info.st_ino else file.resolve(strict=True)
            if key in seen:
                if seen[key][0] != commit:
                    raise ValueError(f"{file.name}: conflicting commit defaults")
                if seen[key][1] != variant:
                    raise ValueError(f"{file.name}: conflicting variant defaults")
                if seen[key][2] != file.suffix.lower():
                    raise ValueError(f"{file.name}: conflicting formats for the same input")
                continue
            seen[key] = commit, variant, file.suffix.lower()
            yield from read_report(file, commit, group_by=args.group_by, variant=variant)
        if not has_report:
            raise ValueError(f"{path}: no reports besides the comparison plan")


def _save(path: Path, data: bytes) -> None:
    """Commit only a fully written, closed report on the same filesystem."""
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            if stream.write(data) != len(data):
                raise OSError("short write")
        os.replace(pending, path)
        pending = None
    except OSError as exc:
        raise ValueError(f"cannot write {path}: {exc}") from exc
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def _write_all(stream, remaining):
    """Complete positive short writes. No progress must never yield a verdict."""
    while remaining:
        accepted = stream.write(remaining)
        if type(accepted) is not int or not 0 < accepted <= len(remaining):
            raise OSError("incomplete stream write")
        remaining = remaining[accepted:]
    stream.flush()


def _send(stream, text: str) -> None:
    if stream is None:
        raise OSError("output stream unavailable")
    if (stream is sys.__stdout__ or stream is sys.__stderr__) and hasattr(stream, "buffer"):
        # A single pre-rendered report needs no intermediate buffer. Avoid
        # leaving a failed write pending for another flush during shutdown.
        stream.flush()
        raw = getattr(stream.buffer, "raw", stream.buffer)
        _write_all(raw, memoryview(text.encode("utf-8")))
    else:
        _write_all(stream, text)  # Text captures, including library callers.


def _redirected_file(stream):
    try:
        fd = stream.fileno()
    except (AttributeError, io.UnsupportedOperation):
        return None  # Text captures without an underlying file.
    info = os.fstat(fd)
    return info if stat.S_ISREG(info.st_mode) else None


def _possible_inputs(argv):
    """Find directory operands even when help or an error interrupted parsing."""
    takes_value = {"--commit", "--group-by", "--variant", "-f", "--format", "-o", "--output", "--expect"}
    flags = {"-h", "--help", "--strict-order", "--fail-on-flaky", "--details"}
    literal = needs_value = False
    for arg in argv:
        if literal:
            yield Path(arg)
        elif arg == "--":
            literal = True
        elif needs_value and (not arg.startswith("-") or arg == "-"):
            needs_value = False
        else:
            needs_value = arg in takes_value
            if arg in flags or arg.partition("=")[0] in takes_value or arg.startswith(("-o", "-f")):
                continue
            # A malformed option or a dash-prefixed name can be ambiguous.
            # Inspect it if it is a directory. Keep checking later operands.
            yield Path(arg)


def _attached_paths(argv):
    """Protect paths even if help stops parsing before the option takes effect."""
    for arg in argv:
        if arg == "--":
            break
        if arg.startswith(("--output=", "--expect=")):
            yield Path(arg.partition("=")[2])
        elif arg.startswith("-"):
            # argparse allows joined short options. Only -h can precede
            # -o in a bundle, since both -f and -o consume the rest.
            option = arg[1:].lstrip("h")
            if option.startswith("o") and len(option) > 1:
                value = option[1:]
                yield Path(value)
                if value.startswith("="):
                    yield Path(value[1:])


class _Parser(argparse.ArgumentParser):
    """Keep diagnostics and help out of the files being analyzed or replaced."""

    def __init__(self, argv, **kwargs):
        super().__init__(**kwargs)
        self.argv = argv
        self.inputs = None

    def _protect(self, stream):
        info = _redirected_file(stream)
        if info is None:
            return
        names = set(map(Path, self.argv))
        names.update(_attached_paths(self.argv))
        # Only scan for help or diagnostics redirected to a regular file. Let
        # scan/stat failures block this write, including errors in subtrees.
        roots = set(self.inputs if self.inputs is not None else _possible_inputs(self.argv))
        for root in names | roots:
            try:
                entry = root.stat()
            except (FileNotFoundError, NotADirectoryError):
                continue
            if os.path.samestat(info, entry):
                raise SystemExit(2)
            if (root in roots and stat.S_ISDIR(entry.st_mode)
                    and any(os.path.samestat(info, p.stat()) for p in _discover(root))):
                raise SystemExit(2)

    def error(self, message):
        try:
            self._protect(sys.stderr)
            _send(sys.stderr, f"{self.prog}: error: {message}\n")
        except (ValueError, OSError):
            pass  # A failed diagnostic must not change an error into a finding.
        raise SystemExit(2) from None

    def print_help(self, file=None):
        stream = sys.stdout if file is None else file
        try:
            self._protect(stream)
            _send(stream, self.format_help())
        except (ValueError, OSError) as exc:
            self.error(str(exc))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _Parser(
        argv,
        prog="python3 -m flake_miner",
        description="Rank flaky tests and group failed attempts in saved JUnit XML and JSON reports.",
        epilog="Exit 0 on success, 1 for gated candidates, 2 on error, 3 for an incomplete comparison plan.",
        allow_abbrev=False,
    )
    parser.add_argument("paths", nargs="+", type=Path, help="report files or directories to search recursively")
    parser.add_argument("--commit", action="append", default=[], metavar="REV",
                        help="fallback revision for untagged results, once for all paths or once per path")
    grouping = parser.add_mutually_exclusive_group()
    grouping.add_argument("--group-by", action="append", default=[], metavar="FIELD",
                          help="compare and retry within matching metadata values (repeat for multiple fields)")
    grouping.add_argument("--variant", action="append", default=[], metavar="LABEL",
                          help="group by variant with a fallback label, once for all paths or once per path")
    parser.add_argument("-f", "--format", choices=("markdown", "md", "json"), default="markdown",
                        help="report format (default: markdown)")
    parser.add_argument("-o", "--output", type=_output_path, metavar="FILE",
                        help="replace a regular file after success (default: stdout)")
    parser.add_argument("--strict-order", action="store_true",
                        help="reject separate pass and fail records in one run without attempt numbers")
    parser.add_argument("--expect", type=Path, metavar="PLAN.json", action="append",
                        help="check planned comparisons, return 3 for missing or skipped executions")
    parser.add_argument("--details", action="store_true",
                        help="show supporting failures by run and planned slots using fallback labels")
    parser.add_argument("--fail-on-flaky", action="store_true", help="return 1 if any candidate is found")
    args = parser.parse_intermixed_args(argv)
    parser.inputs = args.paths
    try:
        fields = ("variant",) if args.variant else args.group_by
        destination = _check_destination(args.output) if args.output else _redirected_file(sys.stdout)
        plan = plan_file = None
        if args.expect:
            if len(args.expect) != 1:
                raise ValueError("supply one --expect plan containing all comparisons")
            path = args.expect[0]
            plan_file = path.stat()
            if not stat.S_ISREG(plan_file.st_mode):
                raise ValueError(f"{path.name}: expected a regular comparison plan file")
            if destination and os.path.samestat(plan_file, destination):
                raise ValueError("output would overwrite the comparison plan")
            plan = read_plan(path, fields)
        report = analyze(_reports(args, destination, plan_file), group_by=fields,
                         plan=plan, strict_order=args.strict_order, details=args.details)
        if args.format == "json":
            text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        else:
            text = markdown(report)
        if args.output:
            _save(args.output, text.encode("utf-8"))
        else:
            _send(sys.stdout, text)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if plan is not None and not report["expectations"]["complete"]:
        return 3
    return int(args.fail_on_flaky and bool(report["flaky_tests"]))


if __name__ == "__main__":
    raise SystemExit(main())
