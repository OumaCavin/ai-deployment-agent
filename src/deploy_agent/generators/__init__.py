"""Artifact generators for container, pipeline and cluster resources."""

from .dockerfile import render_dockerfile
from .dockerignore import (
    NGINX_CONFIG,
    PLATFORM_FILES,
    render_dockerignore,
    render_nginx_config,
)
from .kubernetes import (
    key_vault_secret_name,
    render_manifests,
    service_account_name,
    startup_secret_name,
)
from .pipeline import render_pipeline
from .vm import render_vm_compose, render_vm_script

__all__ = [
    "NGINX_CONFIG",
    "PLATFORM_FILES",
    "render_dockerfile",
    "render_dockerignore",
    "render_manifests",
    "render_nginx_config",
    "render_pipeline",
    "render_vm_compose",
    "render_vm_script",
    "key_vault_secret_name",
    "service_account_name",
    "startup_secret_name",
]
