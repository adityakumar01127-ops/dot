import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from puni_protocol import parse_message

FIXTURES = Path(__file__).resolve().parents[3] / "packages" / "puni-protocol" / "fixtures"
VALID = json.loads((FIXTURES / "valid.json").read_text())
INVALID = json.loads((FIXTURES / "invalid.json").read_text())


@pytest.mark.parametrize("case", VALID, ids=[c["name"] for c in VALID])
def test_valid_fixture_parses(case):
    msg = parse_message(case["message"])
    assert msg.method == case["message"]["method"]
    # round-trip: wire form re-validates identically
    assert parse_message(msg.to_wire()) == msg


@pytest.mark.parametrize("case", INVALID, ids=[c["name"] for c in INVALID])
def test_invalid_fixture_rejected(case):
    with pytest.raises(ValidationError):
        parse_message(case["message"])


def test_raw_json_string_parses():
    msg = parse_message('{"jsonrpc":"2.0","method":"agent.interrupt","params":{"reason":"hotkey"}}')
    assert msg.params.reason == "hotkey"
