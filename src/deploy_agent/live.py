"""Waiting for a workload to answer on its address.

The agent hands over an address that works, so it waits for the application
to answer before it reports the deployment as done. An address that does not
answer is reported as such, with the reason, and never handed over as if it
were live.
"""

from __future__ import annotations

import time

import httpx


def wait_for_url(
    url: str, timeout: float = 60.0, interval: float = 1.0
) -> tuple[bool, str]:
    """Return whether the address answers, and why when it does not.

    A response below four hundred means the application answered. A server
    error does not: the workload is running but it cannot serve, and the
    address is not live.
    """
    if not url:
        return False, "no address was configured"
    deadline = time.monotonic() + timeout
    reason = "the address was never asked"
    while True:
        try:
            response = httpx.get(url, timeout=5.0, follow_redirects=True)
        except Exception as error:  # noqa: BLE001 - the reason is reported
            reason = f"{type(error).__name__}: {error}"
        else:
            if response.status_code < 400:
                return True, f"the workload answered with {response.status_code}"
            reason = f"the workload answered with {response.status_code}"
        if time.monotonic() >= deadline:
            return False, reason
        time.sleep(interval)

