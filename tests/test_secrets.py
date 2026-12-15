"""Tests for the values an application reads at startup.

The agent cannot invent a credential, so it names the values and the
operator supplies them. The values reach the cluster and nowhere else.
"""

from __future__ import annotations

import stat
import subprocess

from deploy_agent.secrets import (
    CREATE_SECRET,
    create_arguments,
    missing_keys,
    read_values_file,
    values_template,
    write_manifest_file,
    write_values_file,
)


def test_the_template_names_the_values_and_holds_none():
    """The file the operator fills in carries no value."""
    content = values_template(["SUPABASE_URL", "STRIPE_SECRET_KEY"], "tour", "apps")

    assert "SUPABASE_URL=" in content
    assert "STRIPE_SECRET_KEY=" in content
    assert "the service tour in the namespace apps" in content
    assert "SUPABASE_URL=\n" in content
    # The template holds no value, so it can be handed to anyone.
    assert "https://" not in content


def test_a_template_of_an_application_without_values_is_still_readable():
    """The file names the rules even when the application reads nothing."""
    content = values_template([])

    assert "The values the application reads" in content
    assert "KEY=value" in content


def test_an_environment_file_is_read_into_values(tmp_path):
    """The file holds KEY=value lines, and a comment is not a value."""
    path = tmp_path / "values.env"
    path.write_text(
        "# the values the application reads\n"
        "SUPABASE_URL=https://example.supabase.co\n"
        "\n"
        'STRIPE_SECRET_KEY="sk_test_123"\n'
        "not a value\n",
        encoding="utf-8",
    )

    values = read_values_file(path)

    assert values == {
        "SUPABASE_URL": "https://example.supabase.co",
        "STRIPE_SECRET_KEY": "sk_test_123",
    }


def test_a_key_without_a_value_is_missing():
    """A key the values do not carry is named, so the operator can supply it."""
    keys = ["SUPABASE_URL", "STRIPE_SECRET_KEY"]

    absent = missing_keys(keys, {"SUPABASE_URL": "https://example.supabase.co"})

    assert absent == ["STRIPE_SECRET_KEY"]


def test_the_values_file_is_read_by_the_owner_only(tmp_path):
    """The file holds the values, so only the owner may read it."""
    path = write_values_file({"SUPABASE_URL": "https://example.supabase.co"})

    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert path.read_text(encoding="utf-8") == "SUPABASE_URL=https://example.supabase.co\n"
    finally:
        path.unlink(missing_ok=True)


def test_the_manifest_file_is_read_by_the_owner_only(tmp_path):
    """The rendered manifest holds the values of the secret."""
    path = write_manifest_file("kind: Secret\n")

    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        path.unlink(missing_ok=True)


def test_the_command_carries_the_name_of_the_file_and_not_the_values(tmp_path):
    """A value in the arguments of a process is a value in the record of the process."""
    path = write_values_file({"SUPABASE_URL": "https://example.supabase.co"})

    try:
        arguments = create_arguments("tour-values", path)
    finally:
        path.unlink(missing_ok=True)

    joined = " ".join(arguments)
    assert f"--from-env-file={path}" in joined
    assert "https://example.supabase.co" not in joined
    assert "tour-values" in joined
    # The secret is rendered first and applied afterwards, so a secret that
    # is already there is updated instead of refused.
    assert "--dry-run=client" in arguments


def test_the_secret_step_has_a_name_of_its_own():
    """The step that creates the secret is not a remediation of a broken workload."""
    assert CREATE_SECRET == "create_secret"


def test_a_machine_without_kubectl_reports_it_and_does_not_trace():
    """The command line of the cluster may not be on the machine."""
    import pytest

    from deploy_agent.config import KubernetesSettings
    from deploy_agent.integrations.kubernetes import KubernetesClient, KubernetesError

    def runner(command, **kwargs):
        raise FileNotFoundError("kubectl")

    client = KubernetesClient(KubernetesSettings(context="kind"), runner=runner)

    with pytest.raises(KubernetesError) as error:
        client.run_admin(["get", "pods"])

    assert "kubectl" in str(error.value)


def test_the_names_of_the_keys_are_read_from_the_cluster():
    """Only the names travel back, and the values stay inside the cluster."""
    from deploy_agent.config import KubernetesSettings
    from deploy_agent.integrations.kubernetes import KubernetesClient

    calls: list[list[str]] = []

    def runner(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(
            command, 0, "SUPABASE_URL\nSTRIPE_SECRET_KEY\n", ""
        )

    client = KubernetesClient(KubernetesSettings(context="kind"), runner=runner)

    keys = client.secret_keys("apps", "tour-values")

    assert keys == ["SUPABASE_URL", "STRIPE_SECRET_KEY"]
    assert "tour-values" in calls[0]
    assert "apps" in calls[0]

def test_a_cluster_that_cannot_be_read_is_not_a_secret_without_keys():
    """A secret that is not there and a cluster that cannot be read differ."""
    from deploy_agent.config import KubernetesSettings
    from deploy_agent.integrations.kubernetes import KubernetesClient

    def absent(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 1, "", 'Error from server (NotFound): secrets "tour-values" not found'
        )

    def unreachable(command, **kwargs):
        raise FileNotFoundError("kubectl")

    settings = KubernetesSettings(context="kind")

    not_there = KubernetesClient(settings, runner=absent).secret_keys("apps", "tour-values")
    out_of_reach = KubernetesClient(settings, runner=unreachable).secret_keys(
        "apps", "tour-values"
    )

    assert not_there == []
    assert out_of_reach is None
