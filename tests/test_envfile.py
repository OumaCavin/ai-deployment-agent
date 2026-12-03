"""Tests for the environment file loader."""

from __future__ import annotations

import os

from deploy_agent.envfile import find_env_file, load_env_file, parse_env_text


def test_parse_env_text_handles_comments_exports_and_quotes():
    values = parse_env_text(
        "\n".join(
            [
                "# a comment",
                "",
                "BITBUCKET_WORKSPACE=oumacavin",
                'export BITBUCKET_AUTH="bearer"',
                "BITBUCKET_USERNAME='x-bitbucket-api-token-auth'",
                "EMPTY=",
                "NO_EQUALS",
                "SPACED=value # trailing comment",
            ]
        )
    )

    assert values["BITBUCKET_WORKSPACE"] == "oumacavin"
    assert values["BITBUCKET_AUTH"] == "bearer"
    assert values["BITBUCKET_USERNAME"] == "x-bitbucket-api-token-auth"
    assert values["EMPTY"] == ""
    assert "NO_EQUALS" not in values
    assert values["SPACED"] == "value"


def test_load_env_file_does_not_override_the_process_environment(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("BITBUCKET_APP_PASSWORD=from-file\n", encoding="utf-8")
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "from-shell")

    applied = load_env_file(env_file)

    assert applied == {}
    assert os.environ["BITBUCKET_APP_PASSWORD"] == "from-shell"


def test_load_env_file_applies_values_that_are_missing(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("BITBUCKET_APP_PASSWORD=from-file\n", encoding="utf-8")
    monkeypatch.delenv("BITBUCKET_APP_PASSWORD", raising=False)

    applied = load_env_file(env_file)

    assert applied == {"BITBUCKET_APP_PASSWORD": "from-file"}
    assert os.environ["BITBUCKET_APP_PASSWORD"] == "from-file"


def test_find_env_file_prefers_the_working_directory(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEPLOY_AGENT_ENV_FILE", raising=False)

    found = find_env_file()

    assert found == (tmp_path / ".env").resolve()


def test_find_env_file_uses_the_explicit_path(tmp_path, monkeypatch):
    explicit = tmp_path / "credentials.env"
    explicit.write_text("A=1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert find_env_file(str(explicit)) == explicit.resolve()


def test_find_env_file_returns_none_when_nothing_is_there(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))

    assert find_env_file() is None
