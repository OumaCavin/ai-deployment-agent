"""A test for the build context of the local path."""

from pathlib import Path

from deploy_agent.cli import main

from test_local_loop import FakeKubernetes, _plan, _successful_steps


def test_the_build_context_keeps_the_credentials_out_of_the_image(
    monkeypatch, tmp_path, capsys
):
    """The file that excludes the environment files sits beside the container file.

    The context of a local build is the folder of the application, so the
    file that keeps a committed environment file out of the image has to
    be there.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEPLOY_AGENT_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("deploy_agent.orchestrator.KubernetesClient", FakeKubernetes)
    _successful_steps(monkeypatch)
    plan_path = _plan(tmp_path, monkeypatch)
    capsys.readouterr()

    main(["local-deploy", "--plan", plan_path, "--output", str(tmp_path / "job.json")])

    ignore = Path(tmp_path) / "app" / "Dockerfile.agent.dockerignore"
    assert ignore.exists()
    assert ".env" in ignore.read_text(encoding="utf-8")
