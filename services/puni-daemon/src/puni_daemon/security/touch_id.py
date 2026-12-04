"""macOS Touch ID / Owner biometric authentication helper (`LocalAuthentication`)."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys

log = logging.getLogger(__name__)

_SWIFT_SNIPPET = """
import Foundation
import LocalAuthentication

let ctx = LAContext()
var err: NSError?
let reason = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "Authenticate Puni Admin"
let sem = DispatchSemaphore(value: 0)
var ok = false

if ctx.canEvaluatePolicy(.deviceOwnerAuthentication, error: &err) {
    ctx.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { success, _ in
        ok = success
        sem.signal()
    }
    _ = sem.wait(timeout: .now() + 25.0)
}
exit(ok ? 0 : 1)
"""


def _verify_owner_sync(reason: str) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        r = subprocess.run(
            ["/usr/bin/swift", "-e", _SWIFT_SNIPPET, reason],
            capture_output=True, text=True, timeout=30, check=False,
        )
        return r.returncode == 0
    except Exception as e:
        log.warning("Touch ID / owner auth unavailable: %s", e)
        return False


async def verify_device_owner(reason: str = "Verify Puni Admin") -> bool:
    """Prompt macOS Touch ID (or system password fallback). Returns True iff verified."""
    return await asyncio.to_thread(_verify_owner_sync, reason)
