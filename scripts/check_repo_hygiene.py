"""Repository hygiene checks.

Verifies the invariants the project holds itself to: English-only content, no
third-party agent attribution strings, a configured commit identity, and the
conventional commit message format.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

# Built at runtime so that this file does not contain the forbidden strings
# it is meant to detect.
FORBIDDEN_STRINGS = (
    "mini" + "max",
    "agent@" + "mini" + "max.com",
)
CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
COMMIT_PATTERN = re.compile(r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9._/-]+\))?!?: .+")
EXPECTED_NAME = "OumaCavin"
EXPECTED_EMAIL = "cavin.otieno012@gmail.com"

SKIP_DIRECTORIES = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build"}
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".yaml", ".yml", ".json", ".toml", ".cfg", ".ini", ".html",
    ".css", ".js", ".sh", ".env", ".example", ".mmd", "",
}


def iter_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRECTORIES for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        yield path


def check_content(root: Path) -> list[str]:
    problems: list[str] = []
    for path in iter_files(root):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        lowered = text.lower()
        for needle in FORBIDDEN_STRINGS:
            if needle in lowered:
                problems.append(f"{path}: contains forbidden string {needle}")
        if CJK_PATTERN.search(text):
            problems.append(f"{path}: contains non-Latin characters")
    return problems


# The environment variables that hold a credential of the agent. A file of
# the repository that carries one of them was written with a credential in
# it, and it would travel to GitHub with the next push.
CREDENTIAL_VARIABLES = (
    "AZURE_DEVOPS_PAT",
    "AZURE_CLIENT_SECRET",
    "BITBUCKET_APP_PASSWORD",
    "AZURE_CONTAINER_REGISTRY_PASSWORD",
    "LLM_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "CHAT_KEY",
    "DEPLOY_AGENT_PORTAL_TOKEN",
)
# A value shorter than this is not a credential, and it would match by
# accident in any file of the repository.
MINIMUM_CREDENTIAL_LENGTH = 8


def credential_values() -> list[tuple[str, str]]:
    """Return the credentials of the environment, with the name of each.

    The check fires only on a machine that holds a credential, and the
    report names the variable and never the value.
    """
    values: list[tuple[str, str]] = []
    for name in CREDENTIAL_VARIABLES:
        value = (os.environ.get(name) or "").strip()
        if len(value) >= MINIMUM_CREDENTIAL_LENGTH:
            values.append((name, value))
    return values


def iter_tracked_files(root: Path):
    """Yield the files of the repository that git tracks.

    The files git ignores hold the credentials of the operator on purpose,
    so only the tracked ones are read.
    """
    listing = run_git(["ls-files"], root)
    for name in listing.splitlines():
        path = root / name
        if path.is_file():
            yield path


def check_credentials(root: Path) -> list[str]:
    """Report a tracked file that carries a credential of the environment.

    A credential belongs in the environment file next to the command and in
    nowhere else, and a file of the repository that carries one would
    publish it to everyone who may read the repository.
    """
    problems: list[str] = []
    values = credential_values()
    if not values:
        return problems
    for path in iter_tracked_files(root):
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name, value in values:
            if value in content:
                problems.append(f"{path}: carries the credential of {name}")
    return problems


def check_history(root: Path) -> list[str]:
    """Report a commit of the history that carries a credential.

    The history is read as one text, so the credential never reaches the
    arguments of a process, and a credential that was published once has
    to be rotated.
    """
    problems: list[str] = []
    values = credential_values()
    if not values:
        return problems
    history = run_git(["log", "--all", "-p"], root)
    for name, value in values:
        if value in history:
            problems.append(
                f"the history carries the credential of {name}: rotate it, and"
                " rewrite the commit that published it"
            )
    return problems


def run_git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def check_identity(root: Path) -> list[str]:
    problems: list[str] = []
    name = run_git(["config", "user.name"], root)
    email = run_git(["config", "user.email"], root)
    if name != EXPECTED_NAME:
        problems.append(f"git user.name is {name!r}, expected {EXPECTED_NAME!r}")
    if email != EXPECTED_EMAIL:
        problems.append(f"git user.email is {email!r}, expected {EXPECTED_EMAIL!r}")
    return problems


def check_commit_messages(root: Path, limit: int = 20) -> list[str]:
    problems: list[str] = []
    log = run_git(["log", f"-{limit}", "--pretty=format:%s"], root)
    if not log:
        return problems
    for subject in log.splitlines():
        if not COMMIT_PATTERN.match(subject):
            problems.append(f"commit message does not follow the required format: {subject}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run repository hygiene checks.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--skip-git", action="store_true", help="skip git identity and commit checks")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    problems = check_content(root)

    problems.extend(check_credentials(root))

    if not args.skip_git and (root / ".git").exists():
        problems.extend(check_identity(root))
        problems.extend(check_commit_messages(root))
        problems.extend(check_history(root))

    if problems:
        for problem in problems:
            print(f"FAIL {problem}")
        return 1

    print("OK repository hygiene checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
