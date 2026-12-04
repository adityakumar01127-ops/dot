import pytest

from puni_daemon.safety.tiers import ActionSpec, Tier, classify


@pytest.mark.parametrize("kind", ["file.delete", "file.overwrite", "message.send", "email.send",
                                  "shell.exec", "network.write", "payment", "password.type"])
def test_destructive_kinds_are_tier2(kind):
    assert classify(ActionSpec(kind=kind)) is Tier.T2


@pytest.mark.parametrize("label", ["Send", "Delete", "Move to Trash", "Pay now", "Checkout",
                                   "Purchase", "Submit order", "Empty Trash", "Transfer funds"])
def test_destructive_labels_escalate_clicks(label):
    assert classify(ActionSpec(kind="click", target_label=label)) is Tier.T2


@pytest.mark.parametrize("role", ["AXSecureTextField", "password", "PasswordBox"])
def test_typing_into_password_fields_is_tier2(role):
    assert classify(ActionSpec(kind="type.text", target_role=role, text="hunter2")) is Tier.T2


def test_typing_shell_escalation_is_tier2():
    assert classify(ActionSpec(kind="type.text", text="sudo rm -rf /")) is Tier.T2


def test_unknown_kind_fails_closed():
    assert classify(ActionSpec(kind="something.new")) is Tier.T2


@pytest.mark.parametrize("kind", ["tree.inspect", "scroll", "window.focus", "media.control", "window.active"])
def test_tier0(kind):
    assert classify(ActionSpec(kind=kind)) is Tier.T0


def test_tier1():
    assert classify(ActionSpec(kind="type.text", target_role="AXTextField", text="hello")) is Tier.T1
    assert classify(ActionSpec(kind="app.open", args={"app": "Safari"})) is Tier.T1
    assert classify(ActionSpec(kind="click", target_label="Open")) is Tier.T1


def test_summary_never_leaks_password_text():
    s = ActionSpec(kind="type.text", target_role="AXSecureTextField", text="hunter2").summary()
    assert "hunter2" not in s
    assert len(ActionSpec(kind="click", target_label="x" * 500).summary()) <= 200
