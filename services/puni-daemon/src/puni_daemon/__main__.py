"""`python -m puni_daemon [--voice]` — binds to 127.0.0.1 only."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from dotenv import load_dotenv
import uvicorn

from .app import create_app
from .os_control import default_adapter
from .runtime import PuniRuntime

HOST = "127.0.0.1"  # never bind publicly: raw audio/OS control stay local


def main() -> None:
    # Auto-load repo root .env (/Users/adityakumar/puni/.env) and local .env if present
    repo_env = Path(__file__).resolve().parents[4] / ".env"
    load_dotenv(repo_env)
    load_dotenv()
    ap = argparse.ArgumentParser(prog="puni-daemon")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--voice", action="store_true", help="start mic/VAD/STT pipeline (needs `voice` extra)")
    ap.add_argument("--null-os", action="store_true", help="use the recording NullAdapter instead of the real OS")
    ap.add_argument("--debug", action="store_true", help="enable /debug endpoints used by tools.demo")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .os_control.null import NullAdapter

    rt = PuniRuntime(adapter=NullAdapter() if args.null_os else default_adapter())
    if not args.voice:
        from .voice_router import VoiceIntentRouter

        VoiceIntentRouter(rt)
    uvicorn.run(create_app(rt, voice=args.voice, debug=args.debug), host=HOST, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
