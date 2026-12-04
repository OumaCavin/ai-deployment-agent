"""Virtual machine deployment path.

A virtual machine runs the container directly. The agent builds the image,
pushes it to a registry the machine can pull from, copies the compose file
to the machine and starts the container there.

Every external command is described before it runs, and the whole list can
be printed without executing anything.
"""

from __future__ import annotations

from pathlib import Path

from .integrations.vm import VMClient
from .local import Step


def compose_image(text: str) -> str:
    """Return the image the compose file runs."""
    import yaml

    try:
        document = yaml.safe_load(text or "") or {}
    except yaml.YAMLError:
        return ""
    services = document.get("services") or {}
    for service in services.values():
        if isinstance(service, dict) and service.get("image"):
            return str(service["image"])
    return ""


def vm_steps(
    *,
    client: VMClient,
    image: str,
    source_root: Path,
    dockerfile: Path,
    compose: Path,
    script: Path,
    service: str,
    docker: str = "docker",
) -> list[Step]:
    """Build the command list of a deployment to a virtual machine.

    The machine pulls the image from a registry, so the image is pushed
    before the compose file is copied. The file and the script that starts
    the application are copied into the directory of the deployment.
    """
    directory = client.directory
    compose_command = client.compose_command
    return [
        Step(
            "build the image",
            (docker, "build", "-t", image, "-f", str(dockerfile), str(source_root)),
        ),
        Step(
            "push the image to the registry",
            (docker, "push", image),
        ),
        Step(
            "create the directory on the machine",
            tuple(client.ssh_command(["mkdir", "-p", directory])),
            ignore_failure=True,
        ),
        Step(
            "copy the compose file to the machine",
            tuple(client.scp_command(compose, f"{directory}/compose.yaml")),
        ),
        Step(
            "copy the deployment script to the machine",
            tuple(client.scp_command(script, f"{directory}/deploy.sh")),
        ),
        Step(
            "start the application",
            tuple(
                client.ssh_command(
                    [
                        f"cd {directory} && {compose_command} up -d"
                        f" --remove-orphans {service}"
                    ]
                )
            ),
        ),
        Step(
            "read the state of the container",
            tuple(
                client.ssh_command(
                    [f"cd {directory} && {compose_command} ps {service}"]
                )
            ),
            show_output=True,
        ),
    ]
