"""Tests for the dry run switch.

The switch has to mean something: a configuration that looks like a guard but
changes nothing is trusted, and that trust is misplaced.
"""

from __future__ import annotations

import pytest

from deploy_agent.cli import _refuse_in_dry_run, main
from deploy_agent.config import Settings
from deploy_agent.errors import ConfigurationError


def test_the_switch_blocks_a_state_change():
    with pytest.raises(ConfigurationError) as error:
        _refuse_in_dry_run(Settings(dry_run=True))

    assert "dry run mode" in str(error.value)
    assert "DEPLOY_AGENT_DRY_RUN" in error.value.hint


def test_the_switch_allows_a_state_change_when_it_is_off():
    _refuse_in_dry_run(Settings(dry_run=False))


def test_execute_is_refused_in_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("DEPLOY_AGENT_DRY_RUN", "true")
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")

    exit_code = main(["execute", "--plan", str(plan), "--approver", "cavin.otieno"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "the agent is in dry run mode" in captured.err


def test_remediate_is_refused_in_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("DEPLOY_AGENT_DRY_RUN", "true")
    job = tmp_path / "job.json"
    job.write_text("{}", encoding="utf-8")

    exit_code = main(
        ["remediate", "--job", str(job), "--action", "restart_rollout", "--approver", "cavin"]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "the agent is in dry run mode" in captured.err


def test_the_switch_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("DEPLOY_AGENT_DRY_RUN", raising=False)

    assert Settings.from_env().dry_run is False
