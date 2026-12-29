"""A successful predicate requires a complete report on the intended channel."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from flake_miner import __main__ as cli


@pytest.mark.parametrize("unbuffered", [False, True])
@pytest.mark.parametrize("gated", [False, True])
def test_process_rejects_truncated_stdout(tmp_path, unbuffered, gated):
    resource = pytest.importorskip("resource")
    if not hasattr(resource, "RLIMIT_FSIZE"):
        pytest.skip("requires a file size limit")
    # Apply the limit only to the new interpreter. Keep stderr on a pipe.
    probe = """
import resource, runpy, signal
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (150, 150))
runpy.run_module("flake_miner", run_name="__main__")
"""
    args = [sys.executable, "-B", "-S"]
    if unbuffered:
        args.append("-u")
    fixture_args = ["fixtures", "-f", "json"]
    if gated:
        fixture_args.append("--fail-on-flaky")
    control = subprocess.run([*args, "-m", "flake_miner", *fixture_args], capture_output=True, timeout=5, check=False)
    assert control.returncode == int(gated) and control.stderr == b""
    assert control.stdout == Path("examples/report.json").read_bytes()
    output = tmp_path / "short"
    with output.open("wb") as stream:
        proc = subprocess.run([*args, "-c", probe, *fixture_args], stdout=stream,
                              stderr=subprocess.PIPE, timeout=5, check=False)
    assert proc.returncode == 2
    assert b"error:" in proc.stderr and b"Traceback" not in proc.stderr
    assert b"Exception ignored" not in proc.stderr
    assert output.read_bytes() == control.stdout[:150]


def test_positive_short_byte_writes_split_inside_utf8():
    class Prefix(io.BytesIO):
        def write(self, data):
            return super().write(data[:2])

    data = "aΔ🔬".encode()
    dest = Prefix()
    cli._write_all(dest, memoryview(data))
    assert dest.getvalue() == data


@pytest.mark.parametrize("fault", [0, -1, None, True, 1.5, "too many", "flush"])
def test_text_stream_cannot_swallow_a_failure(monkeypatch, capsys, fault):
    class Fault(io.StringIO):
        def write(self, data):
            if fault == "flush":
                return super().write(data)
            return len(data) + 1 if fault == "too many" else fault

        def flush(self):
            if fault == "flush":
                raise OSError("failed to flush")

    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", Fault())
        with pytest.raises(SystemExit) as error:
            cli.main(["fixtures", "--fail-on-flaky"])
    assert error.value.code == 2
    assert "error:" in capsys.readouterr().err


def test_captured_text_and_unavailable_stdout(tmp_path, monkeypatch):
    class Prefix(io.StringIO):
        def write(self, data):
            return super().write(data[:37])

    text = Prefix()
    monkeypatch.setattr(sys, "stdout", text)
    assert cli.main(["fixtures"]) == 0
    wanted = Path("examples/report.md").read_text(encoding="utf-8")
    assert text.getvalue() == wanted
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(SystemExit) as error:
        cli.main(["fixtures"])
    assert error.value.code == 2
    dest = tmp_path / "saved"
    assert cli.main(["fixtures", "-o", str(dest)]) == 0
    assert dest.read_text(encoding="utf-8") == wanted


def test_utf8_stdout_under_ascii_host(tmp_path):
    source = tmp_path / "case.json"
    source.write_text(json.dumps([{"test": "Δ", "status": "fail"}]))
    proc = subprocess.run([sys.executable, "-B", "-S", "-m", "flake_miner", str(source), "-f", "json"],
                          env=dict(os.environ, PYTHONIOENCODING="ascii"), capture_output=True, timeout=5, check=False)
    assert proc.returncode == 0 and proc.stderr == b""
    assert "Δ".encode() in proc.stdout
    assert json.loads(proc.stdout)["other_failures"][0]["test"] == "Δ"


@pytest.mark.parametrize("tail", [os.sep, os.sep + ".", os.sep + ".."])
def test_invalid_output_spelling_does_not_replace_file(tmp_path, capsys, tail):
    dest = tmp_path / "prior"
    dest.write_bytes(b"keep")
    with pytest.raises(SystemExit) as error:
        cli.main(["fixtures", "-o", str(dest) + tail])
    assert error.value.code == 2 and "filename" in capsys.readouterr().err
    assert dest.read_bytes() == b"keep"


def test_hard_link_is_one_export_even_under_two_names(tmp_path, capsys):
    source = tmp_path / "a.json"
    source.write_text('[{"test":"T","status":"pass","commit":"v"}]')
    alias = tmp_path / "b.json"
    alias.hardlink_to(source)
    assert cli.main([str(tmp_path), "-f", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["executions"] == 1
    assert report["comparison"]["comparable_tests"] == 0
    for flag in ("--commit", "--variant"):
        with pytest.raises(SystemExit) as error:
            cli.main([str(alias), str(source), flag, "a", flag, "b"])
        assert error.value.code == 2 and "conflicting" in capsys.readouterr().err
    (tmp_path / "c.xml").hardlink_to(source)
    with pytest.raises(SystemExit) as error:
        cli.main([str(tmp_path)])
    assert error.value.code == 2 and "formats" in capsys.readouterr().err


def test_appending_stdout_cannot_modify_an_input(tmp_path):
    source = tmp_path / "case.json"
    source.write_bytes(b"[]")
    with source.open("ab") as dest:
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "flake_miner", str(source)],
                              stdout=dest, stderr=subprocess.PIPE, timeout=5, check=False)
    assert proc.returncode == 2 and b"overwrite" in proc.stderr
    assert source.read_bytes() == b"[]"


@pytest.mark.parametrize("protect", ["input", "nested", "plan", "output", "help"])
def test_auxiliary_output_cannot_append_to_user_files(tmp_path, protect):
    inputs = tmp_path / "data"
    inputs.mkdir()
    source = inputs / "bad.json"
    source.write_bytes(b"{")
    target = tmp_path / "saved"
    target.write_bytes(b"keep")
    plan = tmp_path / "plan.json"
    plan.write_text('{"comparisons":[{"test":"T","commit":"a","runs":[1,2]}]}')
    args = [str(inputs if protect == "nested" else source), f"--expect={plan}", f"-o{target}"]
    if protect == "help":
        args.append("--help")
    alias = tmp_path / "alias"
    victim = {"input": source, "nested": source, "plan": plan}.get(protect, target)
    alias.hardlink_to(victim)
    before = victim.read_bytes()
    with alias.open("ab") as stream:
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "flake_miner", *args],
                              stdout=stream if protect == "help" else subprocess.PIPE,
                              stderr=subprocess.PIPE if protect == "help" else stream,
                              timeout=5, check=False)
    assert proc.returncode == 2 and not proc.stdout and not proc.stderr
    assert victim.read_bytes() == before


def test_regular_diagnostic_log_still_receives_the_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"{")
    log = tmp_path / "error.log"
    with log.open("wb") as stream:
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "flake_miner", str(tmp_path)],
                              stdout=subprocess.PIPE, stderr=stream, timeout=5, check=False)
    assert proc.returncode == 2 and not proc.stdout
    assert "bad.json" in log.read_text()


def redirected(args, target, *, help_output=False):
    with target.open("ab") as stream:
        return subprocess.run(
            [sys.executable, "-B", "-S", "-m", "flake_miner", *map(str, args)],
            stdout=stream if help_output else subprocess.PIPE,
            stderr=subprocess.PIPE if help_output else stream,
            timeout=5, check=False,
        )


@pytest.mark.parametrize("operands, help_output", [
    (["ROOT", "--help"], True), (["-h", "--commit", "v", "ROOT"], True),
    (["--help", "--", "ROOT"], True), (["ROOT", "--unknown"], False),
    (["-f", "bogus", "ROOT"], False), (["ROOT", "--group-by", "status"], False),
])
@pytest.mark.parametrize("direct", [False, True])
def test_early_and_late_messages_respect_inputs(tmp_path, operands, help_output, direct):
    root = tmp_path / "data"
    source = root / "sub" / "case.JSON"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"[]")
    alias = tmp_path / "alias.log"
    alias.hardlink_to(source)
    path = source if direct else root
    args = [path if token == "ROOT" else token for token in operands]
    proc = redirected(args, alias, help_output=help_output)
    assert source.read_bytes() == b"[]"
    assert proc.returncode == 2 and not proc.stdout and not proc.stderr


@pytest.mark.parametrize("flag", ["-o", "-o=", "--output=", "--expect=", "-ho", "-hho", "-ho="])
def test_early_help_respects_attached_paths(tmp_path, flag):
    target = tmp_path / "keep"
    target.write_bytes(b"saved")
    args = [] if flag.startswith("-h") else ["--help"]
    proc = redirected([*args, flag + str(target)], target, help_output=True)
    assert target.read_bytes() == b"saved" and proc.returncode == 2


def test_early_safe_logs_still_work_and_option_values_are_not_roots(tmp_path):
    source = tmp_path / "data"
    source.mkdir()
    (source / "case.json").write_bytes(b"[]")
    # A directory-shaped revision is an option value. Never descend into it.
    log = tmp_path / "log.json"
    proc = redirected(["--help", "--commit", tmp_path, source], log, help_output=True)
    assert proc.returncode == 0 and b"usage:" in log.read_bytes()
    proc = redirected([source, "-f", "bogus"], log)
    assert proc.returncode == 2 and b"error:" in log.read_bytes()


def test_early_scan_error_suppresses_regular_file_write(tmp_path, monkeypatch):
    def incomplete(root):
        raise PermissionError("cannot check inputs")

    monkeypatch.setattr(cli, "_discover", incomplete)
    with (tmp_path / "log").open("a") as stream:
        monkeypatch.setattr(sys, "__stderr__", stream)
        monkeypatch.setattr(sys, "stderr", stream)
        with pytest.raises(SystemExit) as exc:
            cli.main(["-f", "bogus", str(tmp_path)])
        assert exc.value.code == 2
    assert (tmp_path / "log").read_bytes() == b""


@pytest.mark.parametrize("prefix", [["--help", "--"], ["--help"], ["--unknown"]])
def test_uncertain_dash_operand_cannot_be_damaged(tmp_path, prefix, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = Path("-job data")
    folder.mkdir()
    case = folder / "probe.xml"
    case.write_bytes(b"<testsuite/>")
    stream = "stdout" if "--help" in prefix else "stderr"
    with case.open("a") as dest:
        monkeypatch.setattr(sys, stream, dest)
        with pytest.raises(SystemExit) as exc:
            cli.main([*prefix, str(folder)])
    assert case.read_bytes() == b"<testsuite/>" and exc.value.code == 2
