"""Loading of local environment files.

The agent reads its configuration from the process environment. Requiring every
variable to be exported in every terminal is error prone, and it hides the one
thing an operator wants to see: which credentials the agent actually found.

This module loads a `.env` file instead, with the same precedence rules used
by the common toolchains: a value that is already present in the process
environment always wins over the same value written in the file.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import MutableMapping

DEFAULT_ENV_FILENAME = ".env"
ENV_FILE_VARIABLE = "DEPLOY_AGENT_ENV_FILE"


def parse_env_text(text: str) -> dict[str, str]:
    """Parse the content of an environment file into a mapping.

    Comments, blank lines, the optional `export` prefix and quoted values are
    handled. An unquoted value keeps everything up to an inline comment.
    """
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        values[key] = value
    return values


def find_env_file(explicit: str = "") -> Path | None:
    """Locate the environment file to load.

    The explicit path wins, then the path in the environment, then `./.env`,
    then the `.env` next to the installed sources.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    elif os.environ.get(ENV_FILE_VARIABLE):
        candidates.append(Path(os.environ[ENV_FILE_VARIABLE]).expanduser())
    else:
        candidates.append(Path.cwd() / DEFAULT_ENV_FILENAME)
        candidates.append(Path(__file__).resolve().parents[2] / DEFAULT_ENV_FILENAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def sanitize_environment(env: MutableMapping[str, str] | None = None) -> list[str]:
    """Remove the example values from the environment.

    A placeholder that reaches a child process is worse than a missing
    value. kubectl that inherits a kubeconfig path which does not exist
    reads no kubeconfig at all and falls back to a cluster that is not
    there, so the agent removes these values before it runs anything.
    """
    from .config import CONFIGURATION_KEYS, PLACEHOLDER_VALUES

    target = env if env is not None else os.environ
    removed: list[str] = []
    for key in CONFIGURATION_KEYS:
        value = target.get(key)
        if value and value.strip().lower() in PLACEHOLDER_VALUES:
            del target[key]
            removed.append(key)
    return removed


def load_env_file(path: str | Path | None = None, override: bool = False) -> dict[str, str]:
    """Load an environment file into the process environment.

    Returns the values that were applied. Values already present in the
    environment are preserved unless `override` is set, so an explicit export
    always beats the file.
    """
    target = Path(path).expanduser() if path is not None else find_env_file()
    if target is None or not target.is_file():
        return {}
    from .config import PLACEHOLDER_VALUES

    applied: dict[str, str] = {}
    for key, value in parse_env_text(target.read_text(encoding="utf-8")).items():
        if value.strip().lower() in PLACEHOLDER_VALUES:
            continue
        if override or key not in os.environ:
            os.environ[key] = value
            applied[key] = value
    return applied
