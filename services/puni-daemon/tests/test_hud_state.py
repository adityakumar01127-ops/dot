"""HUD state machine unit tests."""
import uuid

import pytest

from puni_daemon.errors import InvalidTransition
from puni_daemon.hud_state import HudStateMachine


def test_starts_dormant():
    assert HudStateMachine().state == "DORMANT"


def test_confirm_requires_summary_and_id():
    m = HudStateMachine()
    with pytest.raises(InvalidTransition):
        m.transition("CONFIRM")
    s = m.transition("CONFIRM", tier2_action_summary="Delete x", request_id=uuid.uuid4())
    assert s.state == "CONFIRM"


def test_unknown_state_rejected():
    with pytest.raises(InvalidTransition):
        HudStateMachine().transition("SLEEPING")


def test_leaving_confirm_clears_request():
    m = HudStateMachine()
    m.transition("CONFIRM", tier2_action_summary="x", request_id=uuid.uuid4())
    s = m.transition("ACTING", label="Deleting")
    assert s.request_id is None and s.tier2_action_summary is None


def test_force_dormant_from_anywhere():
    m = HudStateMachine()
    m.transition("ACTING", label="x")
    assert m.force_dormant().state == "DORMANT"
