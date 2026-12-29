import json

import pytest

from flake_miner.inputs import read_report


@pytest.fixture
def load(tmp_path):
    def parse(data, commit=None, **options):
        if isinstance(data, str):
            path = tmp_path / "report.xml"
            path.write_text(data, encoding="utf-8")
        else:
            path = tmp_path / "history.json"
            path.write_text(json.dumps(data), encoding="utf-8")
        return read_report(path, commit, **options)
    return parse
