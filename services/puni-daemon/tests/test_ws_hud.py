"""WebSocket /ws/hud: state transitions, interrupts, confirm flow, malformed input."""
import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from puni_daemon.app import create_app
from puni_daemon.os_control.null import NullAdapter
from puni_daemon.runtime import PuniRuntime
from puni_daemon.safety.tiers import ActionSpec


def make(timeout=2.0):
    rt = PuniRuntime(adapter=NullAdapter(), gate_timeout_s=timeout)
    return rt, TestClient(create_app(rt, debug=True))


def send(ws, method, params, id_=None):
    msg = {"jsonrpc": "2.0", "method": method, "params": params}
    if id_ is not None:
        msg["id"] = id_
    ws.send_text(json.dumps(msg))


def test_initial_snapshot_is_dormant():
    _, c = make()
    with c.websocket_connect("/ws/hud") as ws:
        assert ws.receive_json() == {"jsonrpc": "2.0", "method": "hud.set_state", "params": {"state": "DORMANT"}}


def test_state_transitions_broadcast_to_all_clients():
    rt, c = make()
    with c.websocket_connect("/ws/hud") as a, c.websocket_connect("/ws/hud") as b:
        a.receive_json(); b.receive_json()
        send(a, "hud.set_state", {"state": "LISTENING"})
        assert a.receive_json()["params"]["state"] == "LISTENING"
        assert b.receive_json()["params"]["state"] == "LISTENING"
        send(a, "hud.set_state", {"state": "ACTING", "label": "Opening Safari"}, id_=1)
        assert a.receive_json()["params"] == {"state": "ACTING", "label": "Opening Safari"}
        assert a.receive_json() == {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}
        assert rt.hud.state == "ACTING"


def test_client_cannot_open_confirm():
    _, c = make()
    with c.websocket_connect("/ws/hud") as ws:
        ws.receive_json()
        send(ws, "hud.set_state", {"state": "CONFIRM", "tier2_action_summary": "x",
                                   "request_id": "3f0e9a52-7c1b-4f7e-9d6a-2b8f1c4e5a10"}, id_=2)
        r = ws.receive_json()
        assert r["error"]["code"] == -32602 and "daemon-owned" in r["error"]["message"]


@pytest.mark.parametrize("start", ["LISTENING", "ACTING"])
def test_interrupt_from_any_state_returns_dormant(start):
    rt, c = make()
    with c.websocket_connect("/ws/hud") as ws:
        ws.receive_json()
        send(ws, "hud.set_state", {"state": start}); ws.receive_json()
        send(ws, "agent.interrupt", {"reason": "hotkey"})
        assert ws.receive_json()["params"] == {"state": "DORMANT"}
        assert rt.interrupts == 1


@pytest.mark.parametrize("raw,code", [
    ("{not json", -32700),
    ('{"jsonrpc":"1.0","method":"agent.interrupt","params":{"reason":"hotkey"}}', -32600),
    ('[1,2]', -32600),
    ('{"jsonrpc":"2.0","method":"os.rm_rf","params":{}}', -32601),
    ('{"jsonrpc":"2.0","method":"hud.set_state","params":{"state":"SLEEPING"}}', -32602),
    ('{"jsonrpc":"2.0","method":"os.action_result","params":{"action_id":"a","status":"ok","tier":0}}', -32600),
])
def test_malformed_frames_return_errors_and_keep_socket_open(raw, code):
    _, c = make()
    with c.websocket_connect("/ws/hud") as ws:
        ws.receive_json()
        ws.send_text(raw)
        assert ws.receive_json()["error"]["code"] == code
        send(ws, "agent.interrupt", {"reason": "click"})  # still alive
        assert ws.receive_json()["params"]["state"] == "DORMANT"


def test_foreign_origin_rejected():
    _, c = make()
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/hud", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def _run_tier2_in_thread(c, out):
    out["resp"] = c.post("/debug/tier2-demo").json()


def test_tier2_end_to_end_approve_over_websocket():
    rt, c = make(timeout=5)
    with c, c.websocket_connect("/ws/hud") as ws:
        ws.receive_json()
        out = {}
        t = threading.Thread(target=_run_tier2_in_thread, args=(c, out)); t.start()
        msg = ws.receive_json()
        assert msg["params"]["state"] == "CONFIRM"
        assert "file.delete" in msg["params"]["tier2_action_summary"]
        assert rt.router.adapter.performed == []  # blocked until confirmed
        send(ws, "agent.confirm_response", {"request_id": msg["params"]["request_id"], "approved": True}, id_=9)
        seen = [ws.receive_json() for _ in range(4)]
        t.join(5)
        assert out["resp"]["status"] == "ok"
        assert len(rt.router.adapter.performed) == 1
        assert {"jsonrpc": "2.0", "id": 9, "result": {"matched": True}} in seen


def test_tier2_end_to_end_interrupt_over_websocket():
    rt, c = make(timeout=5)
    with c, c.websocket_connect("/ws/hud") as ws:
        ws.receive_json()
        out = {}
        t = threading.Thread(target=_run_tier2_in_thread, args=(c, out)); t.start()
        assert ws.receive_json()["params"]["state"] == "CONFIRM"
        send(ws, "agent.interrupt", {"reason": "hotkey"})
        t.join(5)
        assert out["resp"]["status"] == "aborted"
        assert rt.router.adapter.performed == []
        assert rt.hud.state == "DORMANT"


def test_healthz():
    _, c = make()
    r = c.get("/healthz").json()
    assert r["ok"] and r["state"] == "DORMANT" and r["adapter"] == "null"
