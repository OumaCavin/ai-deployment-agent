"""Optional configuration source backed by Azure App Configuration.

The agent reads its configuration from the process environment and from a
local environment file. An installation that keeps its credentials in Azure
App Configuration can point the agent at the same store, so one place holds
the secrets of every tool. The store is read once, at startup, and the
values it holds are treated as environment variables: a value that is
already in the process environment always wins, and only the variables the
agent understands are taken from the store.

The data plane of App Configuration signs its requests with HMAC-SHA256 and
the access key of the store. The scheme is implemented here with the
standard library, so the agent keeps its small dependency list.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timezone
from typing import Any, MutableMapping
from urllib.parse import urlencode, urlsplit

import httpx

DEFAULT_API_VERSION = "2023-11-01"
SIGNED_HEADERS = "x-ms-date;host;x-ms-content-sha256"


def parse_connection_string(connection_string: str) -> tuple[str, str, str]:
    """Return the endpoint, the credential identifier and the access key.

    The connection string has the shape
    ``Endpoint=https://store;Id=identifier;Secret=key``. The access key is
    never printed, never logged and never written anywhere.
    """
    endpoint = ""
    identifier = ""
    secret = ""
    for segment in (connection_string or "").split(";"):
        name, _, value = segment.strip().partition("=")
        name = name.strip().lower()
        value = value.strip()
        if name == "endpoint":
            endpoint = value
        elif name == "id":
            identifier = value
        elif name == "secret":
            secret = value
    return endpoint.rstrip("/"), identifier, secret


def _timestamp() -> str:
    """Return the timestamp the data plane expects in the x-ms-date header."""
    stamp = datetime.now(timezone.utc).strftime("%b, %d %Y %H:%M:%S.%f ")
    return f"{stamp}GMT"


def sign_request(
    method: str,
    url: str,
    body: str,
    endpoint: str,
    identifier: str,
    access_key: str,
    timestamp: str,
) -> dict[str, str]:
    """Return the headers of a signed data plane request."""
    parts = urlsplit(url)
    if endpoint and url.startswith(endpoint):
        query_url = url[len(endpoint) :]
    else:
        query_url = f"{parts.path}?{parts.query}" if parts.query else parts.path
    content_hash = base64.b64encode(
        hashlib.sha256(body.encode("utf-8")).digest()
    ).decode("utf-8")
    string_to_sign = f"{method.upper()}\n{query_url}\n{timestamp};{parts.netloc};{content_hash}"
    digest = hmac.new(
        base64.b64decode(access_key), string_to_sign.encode("utf-8"), hashlib.sha256
    ).digest()
    signature = base64.b64encode(digest).decode("utf-8")
    return {
        "x-ms-date": timestamp,
        "x-ms-content-sha256": content_hash,
        "Authorization": (
            f"HMAC-SHA256 Credential={identifier}"
            f"&SignedHeaders={SIGNED_HEADERS}"
            f"&Signature={signature}"
        ),
    }


def _get(
    url: str,
    endpoint: str,
    identifier: str,
    access_key: str,
    timeout: float,
    client: httpx.Client | None = None,
) -> dict:
    headers = sign_request("GET", url, "", endpoint, identifier, access_key, _timestamp())
    if client is not None:
        response = client.get(url, headers=headers, timeout=timeout)
    else:
        response = httpx.get(url, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()


def fetch_keys(
    endpoint: str,
    identifier: str,
    access_key: str,
    label: str = "",
    api_version: str = DEFAULT_API_VERSION,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> dict[str, str]:
    """Return the key values of an App Configuration store.

    The pages of the store are followed to the end, so the agent sees every
    key the store holds and not only the first page.
    """
    if not endpoint or not identifier or not access_key:
        return {}
    query = {"api-version": api_version}
    if label:
        query["label"] = label
    url = f"{endpoint}/kv?{urlencode(query)}"
    values: dict[str, str] = {}
    seen: set[str] = set()
    while url and url not in seen:
        seen.add(url)
        payload = _get(url, endpoint, identifier, access_key, timeout, client)
        for item in payload.get("items", []) or []:
            key = str(item.get("key", ""))
            if key:
                values[key] = str(item.get("value") or "")
        url = str(payload.get("next_link") or "")
    return values


def load_app_configuration(
    env: MutableMapping[str, str] | None = None,
    timeout: float = 15.0,
) -> list[str]:
    """Fill the environment from Azure App Configuration.

    The store is optional. Only the variables the agent understands are
    taken from it, and only when the process environment does not hold them
    already. A store that cannot be read is not an error: the agent carries
    on with the configuration it has, and the report says what happened.
    """
    from .config import CONFIGURATION_KEYS

    target = env if env is not None else os.environ
    connection_string = str(target.get("AZURE_APP_CONFIG_CONNECTION_STRING") or "").strip()
    if not connection_string:
        return []
    endpoint, identifier, access_key = parse_connection_string(connection_string)
    if not endpoint or not identifier or not access_key:
        return []
    label = str(target.get("AZURE_APP_CONFIG_LABEL") or "").strip()
    api_version = str(target.get("AZURE_APP_CONFIG_API_VERSION") or DEFAULT_API_VERSION).strip()
    try:
        values = fetch_keys(
            endpoint,
            identifier,
            access_key,
            label=label,
            api_version=api_version,
            timeout=timeout,
        )
    except (httpx.HTTPError, ValueError):
        return []
    applied: list[str] = []
    for key, value in values.items():
        if key not in CONFIGURATION_KEYS:
            continue
        if target.get(key):
            continue
        target[key] = value
        applied.append(key)
    return applied


def app_configuration_status(
    connection_string: str,
    label: str = "",
    api_version: str = DEFAULT_API_VERSION,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> tuple[list[str], str]:
    """Report the keys of the store and the reason when it cannot be read.

    The connection string is never part of the answer, and neither is the
    value of a key.
    """
    endpoint, identifier, access_key = parse_connection_string(connection_string or "")
    if not endpoint or not identifier or not access_key:
        return [], "the connection string is incomplete"
    try:
        values = fetch_keys(
            endpoint,
            identifier,
            access_key,
            label=label,
            api_version=api_version,
            timeout=timeout,
            client=client,
        )
    except httpx.HTTPStatusError as error:
        return [], f"HTTP {error.response.status_code}"
    except httpx.HTTPError as error:
        return [], type(error).__name__
    except ValueError as error:
        return [], str(error)
    from .config import CONFIGURATION_KEYS

    keys = sorted(key for key in values if key in CONFIGURATION_KEYS)
    return keys, ""