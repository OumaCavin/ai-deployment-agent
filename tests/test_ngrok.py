"""Tests for the public address of a local workload.

An ngrok tunnel carries the port of the local path to the internet. The
agent reads the address ngrok publishes and hands it over only when the
application answers on it, so a colleague opens an address that works.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deploy_agent.api import create_app
from support import wait_for_job
from deploy_agent.cli import main
from deploy_agent.ngrok import public_url

from test_portal_local import FakeCluster, _plan, _successful_steps

TUNNELS = {
    "tunnels": [
        {
            "name": "command-line",
            "public_url": "https://tidy-river-42.ngrok-free.app",
            "proto": "https",
            "config": {"addr": "http://localhost:8080"},
        },
        {
            "name": "another",
            "public_url": "https://quiet-otter-7.ngrok-free.app",
            "proto": "https",
            "config": {"addr": "http://localhost:9000"},
        },
    ]
}


class FakeResponse:
    """The answer of the local API of ngrok."""

    def __init__(self, payload, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class FakeHttpx:
    """The client the ngrok module reads the tunnels with."""

    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self.payload = payload if payload is not None else {}
        self.error = error

    def get(self, url, timeout=None):
        if self.error is not None:
            raise self.error
        return FakeResponse(self.payload)


def test_the_public_address_is_read_from_the_tunnel(monkeypatch):
    monkeypatch.setattr("deploy_agent.ngrok.httpx", FakeHttpx(TUNNELS))

    assert public_url(local_port=8080) == "https://tidy-river-42.ngrok-free.app"


def test_a_tunnel_to_another_port_is_not_the_address_of_this_workload(monkeypatch):
    """The tunnel is chosen by the port it forwards to."""
    monkeypatch.setattr("deploy_agent.ngrok.httpx", FakeHttpx(TUNNELS))

    assert public_url(local_port=9999) == ""


def test_a_machine_without_ngrok_has_no_public_address(monkeypatch):
    monkeypatch.setattr(
        "deploy_agent.ngrok.httpx", FakeHttpx(error=OSError("ngrok is not running"))
    )

    assert public_url(local_port=8080) == ""


def test_the_command_prints_the_public_address(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr(
        "deploy_agent.cli.ngrok_public_url",
        lambda **kwargs: "https://tidy-river-42.ngrok-free.app",
    )

    exit_code = main(["public-url"])

    assert exit_code == 0
    assert "https://tidy-river-42.ngrok-free.app" in capsys.readouterr().out


def test_the_command_explains_a_missing_tunnel(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.cli.ngrok_public_url", lambda **kwargs: "")

    exit_code = main(["public-url"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "no ngrok tunnel is open" in captured.err
    assert "setup_ngrok.sh" in captured.err
    assert "Traceback" not in captured.err


def test_the_local_deployment_hands_over_the_public_address(
    monkeypatch, tmp_path, sample_app
):
    """The address a colleague can open is the one the agent hands over."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr(
        "deploy_agent.orchestrator.public_url",
        lambda **kwargs: "https://tidy-river-42.ngrok-free.app",
    )
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 200
    job = wait_for_job(client, response.json()["id"])
    assert job["live_url"] == "https://tidy-river-42.ngrok-free.app"
    assert job["extra"]["live_url_local"] == "http://localhost:8080"
    assert job["extra"]["live_url_public"] == "https://tidy-river-42.ngrok-free.app"
    assert job["extra"]["live_url_public_verified"] is True


def test_the_local_address_is_kept_when_the_public_one_does_not_answer(
    monkeypatch, tmp_path, sample_app
):
    """A public address that does not answer is never handed over."""
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeCluster)
    monkeypatch.setattr(
        "deploy_agent.orchestrator.public_url",
        lambda **kwargs: "https://tidy-river-42.ngrok-free.app",
    )
    monkeypatch.setattr(
        "deploy_agent.orchestrator.wait_for_url",
        lambda url, timeout=60.0, interval=1.0: (
            (True, "the workload answered with 200")
            if url.startswith("http://localhost")
            else (False, "ConnectError: connection refused")
        ),
    )
    _successful_steps(monkeypatch)
    app = create_app()
    client = TestClient(app)

    assert _plan(client, sample_app).status_code == 200

    response = client.post("/api/jobs", json={"approver": "cavin.otieno"})

    assert response.status_code == 200
    job = wait_for_job(client, response.json()["id"])
    assert job["live_url"] == "http://localhost:8080"
    assert job["extra"]["live_url_public"] == "https://tidy-river-42.ngrok-free.app"
    assert job["extra"]["live_url_public_verified"] is False


def test_the_setup_script_names_a_tool_that_is_not_on_the_path(tmp_path):
    """A tool that is installed but not on the PATH is named as such."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    home = tmp_path / "home"
    binary = home / ".local" / "bin" / "ngrok"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    script = Path(__file__).resolve().parents[1] / "scripts" / "setup_ngrok.sh"

    result = subprocess.run(
        [bash, str(script)],
        capture_output=True,
        text=True,
        env={"PATH": str(tmp_path), "HOME": str(home)},
    )

    assert result.returncode == 1
    assert "is installed at" in result.stderr
    assert "not on the PATH" in result.stderr


def test_the_setup_script_refuses_without_ngrok(tmp_path):
    """The script says how to install ngrok and starts nothing."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    script = Path(__file__).resolve().parents[1] / "scripts" / "setup_ngrok.sh"

    result = subprocess.run(
        [bash, str(script)],
        capture_output=True,
        text=True,
        env={"PATH": str(tmp_path), "HOME": str(tmp_path)},
    )

    assert result.returncode == 1
    assert "ngrok is not installed" in result.stderr
    assert "dashboard.ngrok.com" in result.stderr
