"""The public address of a local workload.

The local path reaches the application through a tunnel on the machine of
the operator, and that address is only reachable there. An ngrok tunnel
carries the same port to the internet, so a colleague without access to
the machine can open the application.

The agent reads the address from the local API of ngrok. That API holds no
credential, and the authtoken of ngrok stays in the configuration of ngrok
or in the environment of the operator: the agent never reads it, never
writes it and never hands it to a process.
"""

from __future__ import annotations

import httpx


def tunnels(api_port: int = 4040, timeout: float = 3.0) -> list[dict]:
    """Return the tunnels ngrok holds, or an empty list when it is not running.

    The local API of ngrok answers on the loopback interface only, so the
    read never leaves the machine and never carries a credential.
    """
    try:
        response = httpx.get(
            f"http://127.0.0.1:{api_port}/api/tunnels", timeout=timeout
        )
    except Exception:  # noqa: BLE001 - ngrok may simply not be running
        return []
    if response.status_code >= 400:
        return []
    try:
        payload = response.json()
    except ValueError:
        return []
    held = payload.get("tunnels") if isinstance(payload, dict) else None
    return [tunnel for tunnel in (held or []) if isinstance(tunnel, dict)]


def public_url(api_port: int = 4040, local_port: int = 8080) -> str:
    """Return the public address of the tunnel that points at the local port.

    The tunnel is chosen by the port it forwards to, so a tunnel to another
    application of the machine is never mistaken for this one. The address
    is empty when ngrok holds no tunnel for that port.
    """
    for tunnel in tunnels(api_port=api_port):
        config = tunnel.get("config")
        address = str(config.get("addr", "")) if isinstance(config, dict) else ""
        if not address.endswith(f":{local_port}"):
            continue
        url = str(tunnel.get("public_url", "")).strip()
        if url.startswith("https://") or url.startswith("http://"):
            return url
    return ""
