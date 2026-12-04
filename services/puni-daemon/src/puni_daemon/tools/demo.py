"""Demo: cycles the HUD through every state against a running daemon.

    uv run python -m puni_daemon.tools.demo

CONFIRM is daemon-owned, so the demo asks the daemon (via its debug endpoint)
to run a fake Tier 2 action; approve/cancel it in the dot.
"""
from __future__ import annotations

import asyncio
import json
import urllib.request

import websockets

URL = "ws://127.0.0.1:8765/ws/hud"


async def main() -> None:
    async with websockets.connect(URL) as ws:
        print("connected:", await ws.recv())
        for state, label in [("LISTENING", None), ("ACTING", "Opening Safari"), ("DORMANT", None)]:
            params = {"state": state, **({"label": label} if label else {})}
            await ws.send(json.dumps({"jsonrpc": "2.0", "method": "hud.set_state", "params": params}))
            print("->", state, await ws.recv())
            await asyncio.sleep(2)
    print("requesting demo Tier 2 action (approve or cancel in the dot, 15 s timeout)…")
    req = urllib.request.Request("http://127.0.0.1:8765/debug/tier2-demo", method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        print("result:", r.read().decode())


if __name__ == "__main__":
    asyncio.run(main())
