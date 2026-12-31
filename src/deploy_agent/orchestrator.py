"""Deployment orchestration.

The orchestrator is a deterministic state machine. The language model is one
advisory step inside it, never the controller: it can explain a failure or
propose a template variation, but every artifact and every cluster change is
produced by reviewed code and gated by an explicit approval.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from .config import (
    BitbucketSettings,
    DEFAULT_BITBUCKET_WORKSPACE,
    KubernetesSettings,
    Settings,
    VMSettings,
)

from .detection import (
    PACKAGE_NAME,
    candidate_roots,
    detect_bind_address,
    detect_stack,
    source_suffixes,
)
from .diagnosis import (
    build_actions,
    classify,
    extract_code_references,
    extract_error_lines,
    finding_id,
)
from .errors import ConfigurationError
from .ngrok import public_url
from .generators import (
    NGINX_CONFIG,
    PLATFORM_FILES,
    key_vault_secret_name,
    render_dockerfile,
    render_dockerignore,
    render_manifests,
    render_nginx_config,
    render_pipeline,
    render_vm_compose,
    render_vm_script,
    service_account_name,
    startup_secret_name,
)
from .deployments import DeploymentLedger
from .environments import (
    environment_host,
    environment_namespace,
    environment_pipeline_name,
    environment_slug,
)
from .integrations import (
    AzureDevOpsClient,
    BitbucketClient,
    GitHubClient,
    KubernetesClient,
    LLMClient,
)
from .integrations.azure_identity import AzureIdentityClient, AzureIdentityError
from .integrations import git
from .integrations.kubernetes import KubernetesError
from .live import wait_for_url
from .integrations.bitbucket import parse_repository_reference
from .integrations.vm import VMClient
from .repositories import (
    RepositoryAccessError,
    RepositoryReference,
    parse_repository_url,
)
from .prompts import (
    GUIDANCE_INSTRUCTION,
    GUIDANCE_SYSTEM,
    SUGGESTION_INSTRUCTION,
    SUGGESTION_SYSTEM,
    TROUBLESHOOTING_INSTRUCTION,
    TROUBLESHOOTING_SYSTEM,
    extra_instruction,
    prompt_version,
)
from .models import (
    DeploymentJob,
    DeploymentPlan,
    DeploymentRecord,
    DeploymentRequest,
    is_generated_path,
    Finding,
    RemediationAction,
    Suggestion,
    WorkloadIdentity,
    utc_now,
)
from .progress import DONE, FAILED, Progress
from .secrets import (
    CREATE_SECRET,
    create_arguments,
    missing_keys,
    write_manifest_file,
    write_values_file,
)
from .security import (
    AuditLog,
    assert_allowed_remediation,
    credential_values,
    redact,
    sanitise_for_model,
)

# How long a deployment may take to start before the portal is told that
# it did not. The checks that run before the first command are quick,
# and a cluster that cannot be reached is answered at once.
START_TIMEOUT = 60.0


def _format_guidance(result: dict[str, Any]) -> str:
    """Return the advice of the model as the text a reader reads.

    The model answers with an object, and the advice is shown next to the
    job, so it is written as short lines under the two questions the
    prompt asked.
    """
    lines: list[str] = []
    summary = str(result.get("summary", "")).strip()
    if summary:
        lines.append(summary)
    for key, title in (("risks", "What would break"), ("checks", "What to check")):
        items = result.get(key)
        if not isinstance(items, list):
            continue
        values = [str(item).strip() for item in items if str(item).strip()]
        if not values:
            continue
        if lines:
            lines.append("")
        lines.append(f"{title}:")
        lines.extend(f"- {value}" for value in values)
    return "\n".join(lines)[:2000]


def _duration_seconds(created: str, updated: str) -> float:
    """Return how long a deployment took, in seconds."""
    try:
        start = datetime.fromisoformat(created)
        end = datetime.fromisoformat(updated)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, round((end - start).total_seconds(), 3))


def _without_namespace(arguments: Sequence[str]) -> list[str]:
    """Remove an explicit namespace flag, because the client adds its own."""
    cleaned: list[str] = []
    skip = False
    for argument in arguments:
        if skip:
            skip = False
            continue
        if argument in ("-n", "--namespace"):
            skip = True
            continue
        if argument.startswith("--namespace="):
            continue
        cleaned.append(argument)
    return cleaned


def _rollout_unfinished(rollout: dict[str, Any] | None) -> bool:
    """Return whether the rollout of the deployment is unfinished."""
    if not rollout:
        return False
    replicas = int(rollout.get("replicas", 0) or 0)
    updated = int(rollout.get("updated_replicas", 0) or 0)
    ready = int(rollout.get("ready_replicas", 0) or 0)
    unavailable = int(rollout.get("unavailable_replicas", 0) or 0)
    if unavailable > 0:
        return True
    if replicas and (updated < replicas or ready < replicas):
        return True
    for condition in rollout.get("conditions") or []:
        if str(condition.get("type")) == "Progressing" and str(
            condition.get("status")
        ) == "False":
            return True
    return False


def _rollout_words(rollout: dict[str, Any] | None) -> str:
    """Say how far the rollout of the deployment came."""
    state = rollout or {}
    replicas = int(state.get("replicas", 0) or 0)
    ready = int(state.get("ready_replicas", 0) or 0)
    updated = int(state.get("updated_replicas", 0) or 0)
    if not replicas:
        return "the cluster did not report the replicas of the deployment"
    return (
        str(ready)
        + " of "
        + str(replicas)
        + " replicas are ready and "
        + str(updated)
        + " of "
        + str(replicas)
        + " were updated"
    )


READABLE_FILES = (
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "pom.xml",
    "app.py",
    "main.py",
    "wsgi.py",
    "asgi.py",
    "server.js",
    "index.js",
    "app.js",
    "main.js",
    "appsettings.json",
    "program.cs",
    "startup.cs",
    "main.go",
    "main.java",
    "application.java",
    "Dockerfile",
    "README.md",
    "settings.gradle",
    "settings.gradle.kts",
)

# The path that keeps the installed modules out of a change. They are
# built again in the image, and a repository never carries them.
_NO_MODULES = ":(exclude,glob)**/node_modules/**"


def _remote_label(address: str) -> str:
    """Return the address of a remote without its credential.

    The address of a remote may carry a credential in the part before
    the name of the host, and the answer of the agent is read by other
    people, so the credential is removed from it.
    """
    if "://" not in address:
        return address
    head, _, tail = address.partition("://")
    if "@" in tail.split("/")[0]:
        tail = tail.split("@", 1)[1]
    return head + "://" + tail


# The code of a program. The files of an application are read to find the
# modules it requires and the values it reads at startup, so the detector
# sees the whole application and not only its manifest.
SOURCE_SUFFIXES = (
    ".cjs",
    ".cs",
    ".go",
    ".java",
    ".js",
    ".jsx",
    ".kt",
    ".mjs",
    ".py",
    ".ts",
    ".tsx",
)

# The number of source files that are read from one repository. A
# repository with more of them carries generated code, and the facts the
# detector needs are in the first ones.
MAX_SOURCE_FILES = 500

# The length of a file that is read. A generated file carries no fact the
# detector needs, and reading it costs time on every plan.
MAX_SOURCE_LENGTH = 200_000


def _repository_summary(request: DeploymentRequest, workspace: str = "") -> dict[str, str]:
    """Describe the source of a plan without naming a credential.

    The audit trail records which repository a plan was built from, so a
    plan of one team can be told apart from a plan of another one.
    """
    repository = request.repository
    summary = {
        "provider": repository.provider,
        "url": repository.url,
        "branch": repository.branch,
    }
    if repository.provider == "local":
        # A local path is not the address of a repository.
        return summary
    try:
        reference = parse_repository_url(
            repository.url,
            default_owner=workspace,
        )
    except ValueError:
        return summary
    summary["owner"] = reference.owner
    summary["repository"] = reference.repository
    return summary


class DeploymentAgent:
    """Plans, executes and observes deployments."""

    def __init__(
        self,
        settings: Settings,
        ado: AzureDevOpsClient | None = None,
        bitbucket: BitbucketClient | None = None,
        kube: KubernetesClient | None = None,
        llm: LLMClient | None = None,
        audit: AuditLog | None = None,
        ledger: DeploymentLedger | None = None,
        identity: AzureIdentityClient | None = None,
    ) -> None:
        self._settings = settings
        self._ado = ado or (
            AzureDevOpsClient(settings.azure_devops) if settings.azure_devops else None
        )
        self._bitbucket = bitbucket or (
            BitbucketClient(settings.bitbucket) if settings.bitbucket else None
        )
        self._kube = kube or KubernetesClient(settings.local.cluster_settings())
        self._llm = llm or LLMClient(settings.llm)
        self._audit = audit or AuditLog(path=Path(self._settings.audit_log))
        self._ledger = ledger or DeploymentLedger(settings.deployment_ledger)
        self._identity = identity or (
            AzureIdentityClient(settings.azure_identity)
            if settings.azure_identity
            else None
        )
        self._jobs: dict[str, DeploymentJob] = {}
        self._plans: dict[str, DeploymentPlan] = {}
        # The progress of the deployments that are under way. A
        # deployment runs in a thread of its own, and the portal reads
        # the progress from here while the thread runs it.
        self._progress: dict[str, Progress] = {}
        self._workers: dict[str, threading.Thread] = {}

    @property
    def settings(self) -> Settings:
        """The configuration of the agent."""
        return self._settings

    @property
    def audit(self) -> AuditLog:
        """The trail of the actions of the agent."""
        return self._audit

    @property
    def ledger(self) -> DeploymentLedger:
        """The history of the deployments of the agent."""
        return self._ledger

    @property
    def llm_available(self) -> bool:
        """Whether the advisory language model step is configured."""
        return self._llm.available

    @property
    def llm(self) -> LLMClient:
        """The advisory language model client, with its last error."""
        return self._llm

    @property
    def bitbucket_configured(self) -> bool:
        """Whether Bitbucket Cloud credentials are available."""
        return self._bitbucket is not None

    @property
    def bitbucket(self) -> BitbucketClient | None:
        """The Bitbucket client, when it is configured."""
        return self._bitbucket

    @property
    def kubernetes(self) -> KubernetesClient:
        """The Kubernetes client, which is always available."""
        return self._kube

    @property
    def azure_devops_configured(self) -> bool:
        """Whether Azure DevOps credentials are available."""
        return self._ado is not None

    @property
    def azure_identity_configured(self) -> bool:
        """Whether the credential of Azure Resource Manager is available."""
        return self._identity is not None

    def bound_to_machine(self, machine: VMSettings) -> "DeploymentAgent":
        """Return an agent that deploys to the given machine.

        The address of the machine may be stated on the command line,
        so the profile of the agent carries the machine of the request.
        """
        return DeploymentAgent(
            replace(self._settings, vm=machine),
            ado=self._ado,
            bitbucket=self._bitbucket,
            kube=self._kube,
            llm=self._llm,
            audit=self._audit,
            ledger=self._ledger,
            identity=self._identity,
        )

    def bound_to(self, context: str = "", kubeconfig: str = "") -> "DeploymentAgent":
        """Return an agent bound to the cluster a job was deployed against.

        A job records the context and the kubeconfig it was deployed
        against, so a later observation reaches the same cluster even when
        it runs in a new process, and whether that cluster belongs to the
        local path or to the cloud path.
        """
        if not context and not kubeconfig:
            return self
        cluster = KubernetesSettings(
            context=context or self._settings.local.context,
            kubeconfig=kubeconfig or self._settings.local.kubeconfig,
            namespace=self._settings.local.namespace,
        )
        return DeploymentAgent(
            self._settings,
            ado=self._ado,
            bitbucket=self._bitbucket,
            kube=KubernetesClient(cluster),
            llm=self._llm,
            audit=self._audit,
            ledger=self._ledger,
            identity=self._identity,
        )


    def bound_to_plan(self, plan: DeploymentPlan) -> "DeploymentAgent":
        """Return an agent bound to the cluster the plan targets.

        A plan of the local path belongs to the cluster of the local path
        and a plan of the cloud path to the cluster of the cloud path, so
        a secret never lands in a cluster the plan does not target. The
        cloud path reaches its cluster through the pipeline, so it needs
        a kubeconfig of that cluster to hold the values.
        """
        target = plan.request.target
        if target == "vm":
            raise RuntimeError(
                "the machine path has no cluster: the values are read from the"
                " environment of the machine"
            )
        profile = self._settings.local if target == "local" else self._settings.cloud
        context = plan.request.context or profile.context
        kubeconfig = plan.request.kubeconfig or profile.kubeconfig or ""
        if target != "local" and not context and not kubeconfig:
            raise RuntimeError(
                "the cloud path reaches its cluster through the pipeline, and no"
                " kubeconfig of that cluster is configured: name one with"
                " --kubeconfig or in the environment file"
            )
        return self.bound_to(context=context, kubeconfig=kubeconfig)

    def get_job(self, job_id: str) -> DeploymentJob | None:
        """Return a stored job by identifier.

        A deployment that is under way carries the progress of the
        moment, so the reader of the portal sees the deployment as it
        happens and not the state it was in when it started.
        """
        job = self._jobs.get(job_id)
        if job is None:
            return None
        progress = self._progress.get(job_id)
        if progress is not None:
            job.extra = dict(job.extra or {})
            job.extra["progress"] = progress.as_dict()
        return job

    # -- planning ---------------------------------------------------------

    def plan(self, request: DeploymentRequest, token: str = "") -> DeploymentPlan:
        """Build a reviewed deployment plan without touching any cloud system.

        The token reads the repository and is not part of the plan. A plan
        is written to disk and is meant to be reviewed by a person, so it
        never carries a credential.
        """
        self._check_key_vault_references(request)
        request = self._with_default_branch(request, token)
        repository_files, contents, workspace, branch, commit = self._load_repository(
            request, token
        )
        if branch and branch != request.repository.branch:
            request = request.model_copy(
                update={
                    "repository": request.repository.model_copy(update={"branch": branch})
                }
            )
        stack = detect_stack(repository_files, contents)
        if request.container_port:
            stack.port = request.container_port
        # A value the operator declared is a value the application reads,
        # so the workload reads it as well. The declaration is an input of
        # the plan, so the same repository and the same inputs generate
        # the same artifacts.
        declared = [key for key in dict.fromkeys(request.declared_values) if key]
        if declared:
            stack.startup_values = sorted(set(stack.startup_values) | set(declared))
            stack.evidence.append(
                "the operator declared the values: " + ", ".join(declared)
            )

        plan_id = uuid.uuid4().hex[:12]
        image_repository = request.image_repository or request.service_name
        image_tag = self._image_tag(plan_id)
        service_connections = request.service_connections

        artifacts = self._artifacts_for(
            request, stack, image_repository, image_tag, service_connections
        )
        findings = self._validate(artifacts, request, stack)
        findings.extend(self._context_findings(repository_files))
        findings.extend(self._key_vault_findings(request))
        # The address the application binds is read from the source, so
        # a process that cannot be reached from the node is named before
        # the image is built and not after the rollout times out.
        bound = detect_bind_address(contents)
        if bound:
            findings.append(
                "the source binds the application to the loopback address, so the"
                " kubelet cannot reach it from the node and the readiness probe"
                " would never pass: " + bound
            )

        plan = DeploymentPlan(
            id=plan_id,
            request=request,
            stack=stack,
            artifacts=artifacts,
            findings=findings,
            image_tag=image_tag,
            commit_sha=commit["sha"],
            commit_subject=commit["subject"],
            key_vault_references=list(request.key_vault_references),
        )
        self._audit.record(
            "plan.created",
            plan_id=plan_id,
            service=request.service_name,
            stack=stack.language,
            framework=stack.framework,
            evidence=stack.evidence,
            findings=findings,
            repository=_repository_summary(request, self._workspace()),
        )
        self._cleanup(workspace)
        return plan

    def _secret_findings(self, plan: DeploymentPlan, selector: str) -> list[Finding]:
        """Name the values the workload did not receive.

        A value of the operator belongs to the secret of the namespace, and
        a secret that does not carry it means the secret was never created
        or never updated. A value that lives in Azure Key Vault is synced by
        the driver, and a secret that does not carry it means the driver
        could not read the vault, or the secret does not exist there. The
        agent names the value either way, so the reader knows what to fix.
        """
        findings: list[Finding] = []
        namespace = plan.request.namespace
        service = plan.request.service_name
        referenced = {
            reference.name: reference for reference in plan.key_vault_references
        }
        synced = self._kube.secret_sync_times(namespace, selector)

        plain = [key for key in plan.stack.startup_values if key not in referenced]
        if plain:
            secret = startup_secret_name(service)
            keys = self._kube.secret_keys(namespace, secret)
            if keys is not None:
                missing = [key for key in plain if key not in keys]
                if missing:
                    findings.append(
                        Finding(
                            id=finding_id("missing_secret_value", ", ".join(missing)),
                            signature="missing_secret_value",
                            severity="error",
                            summary=(
                                "The secret of the namespace does not carry "
                                + ", ".join(missing)
                                + ", so the workload starts without it. The secret is"
                                " created by the operator, and running the secret"
                                " command again updates it."
                            ),
                            evidence=[
                                f"the secret {secret} holds: "
                                + (", ".join(keys) or "nothing")
                            ],
                            proposed_actions=[],
                            status="open",
                            fix_scope="cluster",
                        )
                    )

        for reference in plan.key_vault_references:
            alias = reference.alias()
            secret = key_vault_secret_name(service, alias)
            keys = self._kube.secret_keys(namespace, secret)
            if keys is None:
                findings.append(
                    Finding(
                        id=finding_id("vault_secret_unreadable", reference.name),
                        signature="vault_secret_unreadable",
                        severity="warning",
                        summary=(
                            "The secret the driver syncs for "
                            + reference.name
                            + " could not be read, so the value that lives in Azure"
                            " Key Vault is not known. The driver reads the vault as"
                            " the workload, so the identity of the namespace and the"
                            " permission of the vault are what to check."
                        ),
                        evidence=[f"the secret {secret} of the namespace"],
                        proposed_actions=[],
                        status="open",
                        fix_scope="cluster",
                    )
                )
                continue
            if alias not in keys:
                findings.append(
                    Finding(
                        id=finding_id("vault_value_missing", reference.name),
                        signature="vault_value_missing",
                        severity="error",
                        summary=(
                            "The driver did not sync "
                            + reference.name
                            + " into the namespace, so the workload starts without"
                            " it. The secret "
                            + reference.secret_name
                            + " in the vault "
                            + reference.vault_name()
                            + " was not read, or the version of it does not exist."
                        ),
                        evidence=[
                            f"the secret {secret} holds: "
                            + (", ".join(keys) or "nothing")
                        ]
                        + [f"the driver synced at {stamp}" for stamp in synced],
                        proposed_actions=[],
                        status="open",
                        fix_scope="cluster",
                    )
                )
        return findings

    def _key_vault_findings(self, request: DeploymentRequest) -> list[str]:
        """Say whether the cluster can sync the references of the vault.

        The driver is not the agent's to install, so the agent checks it
        and reports what it finds. A cluster it cannot reach leaves the
        question open, and the plan says so.
        """
        if not request.key_vault_references:
            return []
        findings: list[str] = []
        try:
            bound = self.bound_to(
                context=request.context, kubeconfig=request.kubeconfig
            )
        except RuntimeError:
            findings.append(
                "the cluster of the path could not be reached, so the Key Vault"
                " CSI driver could not be checked; without the driver the"
                " values of the vault never reach the namespace"
            )
            return findings
        context = bound.kubernetes.current_context()
        code, _ = bound.kubernetes.probe(
            ["get", "crd", "secretprovidersclasses.secrets-store.csi.x-k8s.io"],
            context=context,
        )
        if code != 0:
            findings.append(
                "the cluster carries no SecretProviderClass, so the Key Vault CSI"
                " driver is missing and the values of the vault will not arrive"
            )
        else:
            findings.append(
                "the cluster carries the Key Vault CSI driver, so the values of"
                " the vault are synced into the namespace"
            )
        return findings

    def _check_key_vault_references(self, request: DeploymentRequest) -> None:
        """Refuse a reference that the path of the plan cannot honour.

        The Key Vault CSI driver syncs the value into the namespace of the
        cloud path, and the local and machine paths carry no driver, so a
        reference there would name a value that never arrives.
        """
        references = list(request.key_vault_references)
        if not references:
            return
        if request.target != "cloud":
            raise ConfigurationError(
                "the Key Vault reference belongs to the cloud path: the Key"
                " Vault CSI driver syncs the value into the namespace, and the"
                " local and machine paths carry no driver to sync it",
                hint=(
                    "Build the plan with --target cloud, or supply the value in"
                    " the panel of the values instead."
                ),
            )
        for reference in references:
            if not (reference.name or "").strip():
                raise ConfigurationError(
                    "a Key Vault reference needs the name of the value the"
                    " application reads",
                    hint="Write it as NAME=VAULT/SECRET.",
                )
            if not (reference.vault_uri or "").strip() or not (
                reference.secret_name or ""
            ).strip():
                raise ConfigurationError(
                    f"the Key Vault reference for {reference.name} needs the"
                    " address of the vault and the name of the secret in it",
                    hint="Write it as NAME=VAULT/SECRET, for example"
                    " STRIPE_SECRET_KEY=my-vault/stripe-secret.",
                )

    def guidance(self, plan: DeploymentPlan) -> tuple[str, str]:
        """Ask the model what the plan misses, according to the rules.

        The model reads the rules of the agent, which live in the package
        next to the code that applies them, so its review follows the same
        contract the generators write to. The answer is advisory: it never
        changes the artifacts, the findings or the cluster. It travels with
        the job, so a reader sees what the model thought next to what the
        agent did.

        The answer is the advice and the reason there is none. A reader of
        a job record has to know whether the model was silent, switched
        off or misconfigured.
        """
        if not self._llm.available:
            return "", self._llm.unavailable_reason()
        payload = {
            "plan_id": plan.id,
            "stack": plan.stack.model_dump(),
            "findings": list(plan.findings),
            "artifacts": sorted(plan.artifacts.as_file_map()),
            "repository": {
                "provider": plan.request.repository.provider,
                "url": plan.request.repository.url,
                "branch": plan.request.repository.branch,
            },
            "request": {
                "target": plan.request.target,
                "service_name": plan.request.service_name,
                "namespace": plan.request.namespace,
                "image_repository": plan.request.image_repository,
                "image_registry": plan.request.image_registry,
                "live_url_host": plan.request.live_url_host,
            },
        }
        result = self._llm.complete_json(
            system=GUIDANCE_SYSTEM,
            payload=payload,
            instruction=GUIDANCE_INSTRUCTION
            + extra_instruction(plan.request.extra_prompts),
        )
        # The trail says which prompts answered and what the answer cost,
        # so a reader of the record can tell the versions apart and can
        # read the price of the advisory step.
        self._audit.record(
            "model.guidance",
            plan_id=plan.id,
            prompt_version=prompt_version(),
            usage=self._llm.last_call,
            answered=bool(result),
        )
        if not result:
            return "", self._llm.unavailable_reason()
        return _format_guidance(result), ""

    def _artifacts_for(
        self,
        request: DeploymentRequest,
        stack: Any,
        image_repository: str,
        image_tag: str,
        service_connections: Any = None,
    ) -> Any:
        """Render the artifacts of a plan.

        The same call renders the artifacts of a new plan and the
        artifacts of a plan whose values the operator declared, so both
        carry the same image and the same rules.
        """
        dockerfile = render_dockerfile(stack)
        # The context of the build is the whole repository, so the file
        # that keeps the credentials out of the image belongs with the
        # artifacts.
        files = {".dockerignore": render_dockerignore(stack)}
        if stack.language == "unknown":
            # A repository without a runtime serves its files, and the
            # server of that image listens on 8080 out of the box. The
            # plan names another port, so the image needs a
            # configuration that listens on it.
            files[NGINX_CONFIG] = render_nginx_config(stack.port)
        if request.target == "vm":
            # A virtual machine runs the container directly, so the
            # artifacts of that path are a compose file and the script
            # that starts it, not the manifests of a cluster.
            image = self._image_reference(request, image_repository, image_tag)
            manifests = {}
            pipeline_yaml = ""
            files.update(
                {
                    "vm/compose.yaml": render_vm_compose(request, stack, image),
                    "vm/deploy.sh": render_vm_script(request, self._vm_runtime()),
                }
            )
            return self._artifacts(dockerfile, pipeline_yaml, manifests, files)
        connections = service_connections or request.service_connections
        manifests = render_manifests(request, stack, image_repository, image_tag)
        pipeline_yaml = render_pipeline(
            request,
            stack,
            image_repository=image_repository,
            image_tag=image_tag,
            source_endpoint=connections.source or "bitbucket-cloud",
            registry_endpoint=connections.registry or "acr-service-connection",
            cluster_endpoint=connections.cluster or "kubernetes-service-connection",
            manifests=sorted(manifests),
        )
        return self._artifacts(dockerfile, pipeline_yaml, manifests, files)

    def declare_values(self, plan: DeploymentPlan, keys: Sequence[str]) -> list[str]:
        """Record the values the operator declares and render the plan again.

        A value the detector cannot see, because the application reads it
        in a way no pattern matches, is still a value the application
        reads. The operator names it, the plan records it as an input and
        the workload reads it, so the secret is of use to the deployment
        and not only to the operator.
        """
        declared = [
            key
            for key in dict.fromkeys(keys)
            if key and key not in plan.request.declared_values
        ]
        if not declared:
            return []
        request = plan.request.model_copy(
            update={
                "declared_values": sorted(
                    set(plan.request.declared_values) | set(declared)
                )
            }
        )
        stack = plan.stack.model_copy(
            update={
                "startup_values": sorted(
                    set(plan.stack.startup_values) | set(declared)
                )
            }
        )
        evidence = [
            line
            for line in stack.evidence
            if not line.startswith("the operator declared the values:")
        ]
        evidence.append("the operator declared the values: " + ", ".join(declared))
        stack = stack.model_copy(update={"evidence": evidence})
        image_repository = request.image_repository or request.service_name
        artifacts = self._artifacts_for(
            request,
            stack,
            image_repository,
            plan.image_tag or self._image_tag(plan.id),
        )
        plan.request = request
        plan.stack = stack
        plan.artifacts = artifacts
        self._audit.record(
            "plan.values_declared",
            plan_id=plan.id,
            values=declared,
            service=request.service_name,
        )
        return declared

    # -- the identity of the workload --------------------------------------

    def identity_preview(self, plan: DeploymentPlan) -> dict[str, Any]:
        """Say what the identity of the workload would be, without creating it.

        A dry run names the objects and touches nothing. The names come
        from the plan, so the reader sees the names the step would use.
        """
        references = list(
            plan.key_vault_references or plan.request.key_vault_references
        )
        service = plan.request.service_name
        namespace = plan.request.namespace
        identity_name = f"{service}-identity"
        resource_group = ""
        cluster_name = ""
        if self._identity is not None:
            settings = self._identity.settings
            identity_name = settings.identity_name.strip() or identity_name
            resource_group = settings.resource_group
            cluster_name = settings.cluster_name
        account = service_account_name(service)
        return {
            "identity_name": identity_name,
            "service_account": account,
            "namespace": namespace,
            "subject": f"system:serviceaccount:{namespace}:{account}",
            "resource_group": resource_group,
            "cluster_name": cluster_name,
            "vaults": list(
                dict.fromkeys(reference.vault_name() for reference in references)
            ),
            "references": [reference.name for reference in references],
            "configured": self._identity is not None,
        }

    def prepare_workload_identity(
        self, plan: DeploymentPlan, approver: str
    ) -> dict[str, Any]:
        """Create the Azure identity the workload reads the vault with.

        Three objects are written: the managed identity, the federated
        credential that makes the identity trust the cluster, and the
        role that lets the identity read the vault. Every one of them is
        written with a call that creates or reads, so the step can run
        again without changing what is already there.

        The step is not part of the deployment. It waits for its own
        approval, and the plan it changes is rendered again, so the
        manifests name the identity the pod runs as.
        """
        if not (approver or "").strip():
            raise PermissionError(
                "the Azure identity needs the name of the person who approved it"
            )
        if plan.request.target != "cloud":
            raise ConfigurationError(
                "the Azure identity belongs to the cloud path: the Key Vault CSI"
                " driver of the cluster syncs the values with it",
                hint=(
                    "Build the plan with --target cloud, or supply the value in"
                    " the panel of the values instead."
                ),
            )
        references = list(
            plan.key_vault_references or plan.request.key_vault_references
        )
        if not references:
            raise ValueError(
                "the plan names no value that lives in Azure Key Vault, so it needs"
                " no identity to read one"
            )
        if self._identity is None:
            raise ConfigurationError(
                "the credential of Azure Resource Manager is not configured",
                hint=(
                    "Set AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET,"
                    " AZURE_SUBSCRIPTION_ID, AZURE_RESOURCE_GROUP and"
                    " AZURE_CLUSTER_NAME in the environment file next to the"
                    " command, and run 'deploy-agent doctor' to see what the agent"
                    " found."
                ),
            )
        settings = self._identity.settings

        preview = self.identity_preview(plan)
        identity_name = preview["identity_name"]
        namespace = plan.request.namespace
        account = preview["service_account"]
        subject = preview["subject"]

        # The cluster signs the token of a pod only when its issuer is on,
        # and an identity that trusts a cluster that signs nothing is of
        # no use, so the issuer is read before the identity is written.
        issuer = self._identity.oidc_issuer()
        location = self._identity.cluster_location()
        identity = self._identity.ensure_managed_identity(identity_name, location)
        properties = identity.get("properties") or {}
        client_id = str(properties.get("clientId") or "")
        principal_id = str(properties.get("principalId") or "")
        resource_id = str(identity.get("id") or "")
        if not client_id or not principal_id:
            raise AzureIdentityError(
                "the identity was written, but Azure named no client id and no"
                " principal for it, so the role cannot be given to it"
            )
        credential_name = f"{identity_name}-{namespace}"
        self._identity.ensure_federated_credential(
            resource_id, credential_name, issuer, subject
        )

        vaults: list[str] = []
        for reference in references:
            vault_name = reference.vault_name()
            if vault_name in vaults:
                continue
            # The role is given on the vault and on nothing else, so the
            # identity reads the secrets of that vault and no other
            # resource of the subscription.
            scope = self._identity.vault_resource_id(vault_name)
            self._identity.ensure_role_assignment(principal_id, scope)
            vaults.append(vault_name)

        # A reference names a value the application reads, so the
        # workload reads it. A value the detector did not see is added to
        # the values of the plan, and the evidence of the plan says so.
        named = [reference.name for reference in references]
        missing = [name for name in named if name not in plan.stack.startup_values]
        stack = plan.stack
        if missing:
            stack = plan.stack.model_copy(
                update={
                    "startup_values": sorted(
                        set(plan.stack.startup_values) | set(missing)
                    )
                }
            )
            evidence = [
                line
                for line in stack.evidence
                if not line.startswith("the values that live in Azure Key Vault:")
            ]
            evidence.append(
                "the values that live in Azure Key Vault: " + ", ".join(missing)
            )
            stack = stack.model_copy(update={"evidence": evidence})

        # The findings of the plan are read again, so the ones this step
        # answers do not stand in the way any more.
        answered = self._validate(plan.artifacts, plan.request, plan.stack)

        # The pod names the identity it runs as, so the references carry
        # the client id of it and the manifests are rendered again.
        updated = [
            reference.model_copy(
                update={"client_id": client_id, "tenant_id": settings.tenant_id}
            )
            for reference in references
        ]
        request = plan.request.model_copy(update={"key_vault_references": updated})
        image_repository = request.image_repository or request.service_name
        artifacts = self._artifacts_for(
            request,
            stack,
            image_repository,
            plan.image_tag or self._image_tag(plan.id),
        )
        plan.request = request
        plan.stack = stack
        plan.artifacts = artifacts
        plan.key_vault_references = updated
        findings = [
            finding for finding in plan.findings if finding not in answered
        ]
        for finding in self._validate(artifacts, request, stack):
            if finding not in findings:
                findings.append(finding)
        plan.findings = findings

        plan.workload_identity = WorkloadIdentity(
            identity_name=identity_name,
            client_id=client_id,
            tenant_id=settings.tenant_id,
            principal_id=principal_id,
            resource_id=resource_id,
            service_account=account,
            namespace=namespace,
            issuer=issuer,
            subject=subject,
            federated_credential=credential_name,
            vaults=vaults,
        )
        self._audit.record(
            "identity.prepared",
            plan_id=plan.id,
            identity=identity_name,
            client_id=client_id,
            service_account=account,
            namespace=namespace,
            issuer=issuer,
            subject=subject,
            federated_credential=credential_name,
            vaults=vaults,
            approver=approver,
        )
        return {
            "plan_id": plan.id,
            "identity_name": identity_name,
            "client_id": client_id,
            "tenant_id": settings.tenant_id,
            "service_account": account,
            "namespace": namespace,
            "issuer": issuer,
            "subject": subject,
            "federated_credential": credential_name,
            "vaults": vaults,
            "role": "Key Vault Secrets User",
            "values": named,
            "approver": approver,
            "service_account_manifest": "k8s/service-account.yaml",
        }

    # -- changes in the repository -----------------------------------------

    def change_target(self, plan: DeploymentPlan) -> str:
        """Return where a change in the source of an application lands.

        The plan may name the target, and then the plan decides. The
        configured target is the answer when the plan names none.
        """
        stated = (plan.request.repository_change_target or "").strip().lower()
        if not stated:
            return self._settings.repository.change_target
        if stated not in {"local", "remote", "both"}:
            raise ConfigurationError(
                f"the repository change target of the plan is {stated!r}",
                hint="Choose local, remote or both.",
            )
        return stated

    def repository_command(self, plan: DeploymentPlan, step_id: str) -> list[str]:
        """Return the arguments of the command of a step of the repository.

        The command is built by the agent from the name of the module the
        source requires, so a step the model named never carries a
        command of its own, and the name is checked before it reaches a
        command line.
        """
        if not step_id.startswith("declare:"):
            raise ValueError(
                "the step does not change the manifest of the application"
            )
        module = step_id.split(":", 1)[1]
        if not PACKAGE_NAME.match(module):
            raise ValueError("the name of the module is not one npm can install")
        if plan.stack.language != "node":
            raise ValueError(
                "the agent installs a module of a Node application only"
            )
        return ["npm", "install", module, "--save"]

    def working_copy_path(self, plan: DeploymentPlan) -> Path:
        """Return the folder of the checkout the agent changes."""
        return self._working_copy_path(plan)

    def diff_of(self, root: Path) -> str:
        """Return the difference between a checkout and its origin."""
        return self._diff_of(root)

    def _working_copy_path(self, plan: DeploymentPlan) -> Path:
        """Return the folder of the checkout the agent changes."""
        base = self._settings.repository.work_dir or (
            Path(os.path.expanduser("~")) / ".deploy-agent" / "work"
        )
        source_dir = self._settings.repository.source_dir or "source"
        return Path(base) / plan.id / source_dir

    def _working_copy(self, plan: DeploymentPlan, token: str = "") -> Path:
        """Return the checkout the agent changes.

        Every plan has a checkout of its own, so a change of one
        application never touches another. A folder of the operator is
        copied, so the change never touches the working tree either.
        """
        root = self._working_copy_path(plan)
        if (root / ".git").exists():
            return root
        request = plan.request
        if request.repository.provider == "local":
            source = Path(request.repository.url).resolve()
            # The remote of the source is remembered, so a branch of the
            # change can be pushed to the repository the source came
            # from. The tree of the operator is never touched.
            remote = git.remote_url(source)
            root.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                source,
                root,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("node_modules", ".git", "dist", "build"),
            )
            # The copy has no history, so it gets one: the diff of the
            # change is read against it.
            git.run(root, ["init", "--quiet"])
            git.run(root, ["add", "--all"])
            git.run(
                root,
                [
                    "-c",
                    "user.email=agent@deploy-agent",
                    "-c",
                    "user.name=deploy-agent",
                    "commit",
                    "--quiet",
                    "--message",
                    "the state before the change",
                ],
            )
            if remote:
                git.run(root, ["remote", "add", "origin", remote])
            return root
        root.parent.mkdir(parents=True, exist_ok=True)
        self.checkout_source(request, root, token)
        return root

    def _diff_of(self, root: Path) -> str:
        """Return the difference between the checkout and its origin.

        A file that is new is part of the change, so the review names
        every file the change touches.
        """
        # The modules that the command installed are not part of the
        # change: they are built again in the image.
        git.run(root, ["add", "--intent-to-add", "--all", "--", ".", _NO_MODULES])
        stat = git.run(root, ["diff", "--stat"])
        diff = git.run(root, ["diff"])
        if diff.returncode != 0:
            return ""
        if not (diff.stdout or "").strip():
            return ""
        summary = (stat.stdout or "").strip()
        detail = (diff.stdout or "").strip()
        return summary + chr(10) + detail

    def apply_repository_step(
        self,
        plan: DeploymentPlan,
        step_id: str,
        approver: str,
        token: str = "",
    ) -> dict:
        """Run a step of the repository in a checkout of the source.

        The command never runs in a cluster: it changes the source, and
        the image is built from the source afterwards. The change waits
        for the approval of the person who accepted it, and that approval
        is not the approval of the deployment.
        """
        if not (approver or "").strip():
            raise PermissionError(
                "a change of the source needs the name of the person who accepted it"
            )
        target = self.change_target(plan)
        if not self._settings.repository.local_enabled:
            # The command of the step runs in the working copy of the
            # machine, whatever the target is, so a working copy that is
            # not available means the change has nowhere to be made.
            raise ConfigurationError(
                "the change would land nowhere",
                hint=(
                    "The working copy of the machine is not available for the"
                    " changes of this deployment. Set"
                    " DEPLOY_AGENT_REPOSITORY_LOCAL_ENABLED to true, or choose the"
                    " target remote."
                ),
            )
        arguments = self.repository_command(plan, step_id)
        root = self._working_copy(plan, token)
        before = self._diff_of(root)
        try:
            result = subprocess.run(
                arguments,
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
            )
        except FileNotFoundError as error:
            raise RuntimeError(
                "the command of the step is not on this machine: "
                f"{arguments[0]} ({error})"
            ) from error
        diff = self._diff_of(root)
        changed = bool(diff) and diff != before
        self._audit.record(
            "repository.step_applied",
            plan_id=plan.id,
            step=step_id,
            command=" ".join(arguments),
            returncode=result.returncode,
            changed=changed,
            approver=approver,
        )
        return {
            "step": step_id,
            "command": " ".join(arguments),
            "root": str(root),
            "returncode": result.returncode,
            "output": (result.stdout or "")[-2000:],
            "error": (result.stderr or "")[-2000:],
            "diff": diff,
            "changed": changed,
            "target": target,
        }

    def _branch_name(self, plan: DeploymentPlan) -> str:
        """Return the name of the branch the agent pushes."""
        prefix = self._settings.repository.branch_prefix or "agent/"
        stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
        return f"{prefix}{stamp}-{plan.id[:6]}"

    def publish_repository_change(
        self,
        plan: DeploymentPlan,
        approver: str,
        token: str = "",
    ) -> dict:
        """Push the change of the working copy to a branch of the repository.

        The branch waits for a review of the diff, and the review is the
        approval of the person who accepted the change.
        """
        if not (approver or "").strip():
            raise PermissionError(
                "publishing a change needs the name of the person who accepted it"
            )
        target = self.change_target(plan)
        if target not in {"remote", "both"}:
            raise ConfigurationError(
                "the change target does not publish to a branch of the repository",
                hint=(
                    "Choose the target remote or both for the repository changes of"
                    " this deployment."
                ),
            )
        if not self._settings.repository.remote_enabled:
            # The plan may name a target the configuration does not, and
            # the modes still decide where a change may land.
            raise ConfigurationError(
                "the change would land nowhere",
                hint=(
                    "A branch of the remote repository is not available for the"
                    " changes of this deployment. Set"
                    " DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED to true, or choose"
                    " the target local."
                ),
            )
        if not self._settings.repository.remote_enabled:
            raise ConfigurationError(
                "a branch of the remote repository is not available",
                hint=(
                    "Set DEPLOY_AGENT_REPOSITORY_REMOTE_ENABLED to true, or choose"
                    " the target local for this deployment."
                ),
            )
        root = self._working_copy(plan, token)
        remote = git.remote_url(root)
        if not remote:
            raise ConfigurationError(
                "this deployment has no remote repository to publish to",
                hint=(
                    "The source of the deployment is a folder without a remote."
                    " Choose the target local for this deployment."
                ),
            )
        if self._settings.repository.require_diff_review and not self._diff_of(root):
            raise ConfigurationError(
                "there is no change to publish",
                hint=(
                    "The checkout of the source carries no change, so the branch"
                    " would hold nothing to review."
                ),
            )
        branch = self._branch_name(plan)
        git.run(root, ["checkout", "--quiet", "-b", branch])
        git.run(root, ["add", "--all", "--", ".", _NO_MODULES])
        git.run(
            root,
            [
                "-c",
                "user.email=agent@deploy-agent",
                "-c",
                "user.name=deploy-agent",
                "commit",
                "--quiet",
                "--message",
                f"the agent applies {plan.stack.language} changes of the deployment",
            ],
        )
        username, secret = self._push_credential(plan, token, remote)
        result = git.push(
            root,
            branch,
            username=username,
            token=secret,
        )
        pushed = result.returncode == 0
        self._audit.record(
            "repository.change_published",
            plan_id=plan.id,
            branch=branch,
            pushed=pushed,
            approver=approver,
        )
        return {
            "branch": branch,
            "pushed": pushed,
            "provider": self._settings.repository.remote_provider,
            "remote": _remote_label(remote),
            "output": (result.stdout or "")[-1000:],
            "error": (result.stderr or "")[-1000:],
        }

    def _push_credential(
        self, plan: DeploymentPlan, token: str, remote: str = ""
    ) -> tuple[str, str]:
        """Return the credential the push uses.

        A remote that is a folder of this machine, or an address that
        ssh reads, needs no credential. An address that https reads
        needs one, and it is asked for again when the change is pushed:
        the agent never stores it.
        """
        address = (remote or "").strip()
        if not address.lower().startswith(("http://", "https://")):
            return "", ""
        provider = self._settings.repository.remote_provider
        host = urlparse(address).hostname or ""
        if "github" in host:
            provider = "github"
        elif "bitbucket" in host:
            provider = "bitbucket"
        if provider == "github":
            client = GitHubClient(token)
            if not client.authenticated:
                raise ConfigurationError(
                    "the GitHub credential is not configured",
                    hint=(
                        "Set GITHUB_TOKEN in the shell or in a .env file next to the"
                        " command, then retry."
                    ),
                )
            return "x-access-token", client._token
        client = self._bitbucket_client(token)
        if client is None:
            raise ConfigurationError(
                "Bitbucket credentials are not configured",
                hint=(
                    "Set BITBUCKET_APP_PASSWORD in the shell or in a .env file next"
                    " to the command, then retry."
                ),
            )
        username, password = client._auth()
        return username, password

    # -- suggestions -------------------------------------------------------

    def suggestion_options(
        self, plan: DeploymentPlan, findings: Sequence[Finding] = ()
    ) -> list[Suggestion]:
        """Return the steps that would fix the open findings.

        The list is built by the agent and not by the model: the model
        only ranks it and explains it. A step that changes the repository
        carries the command that applies it, because the agent never
        edits the source of an application.
        """
        options: list[Suggestion] = []
        stack = plan.stack
        if stack.startup_values:
            name = startup_secret_name(plan.request.service_name)
            options.append(
                Suggestion(
                    id=CREATE_SECRET,
                    kind="secret",
                    title=(
                        f"create the secret {name} with the values the application"
                        " reads"
                    ),
                    reason=(
                        "the application reads these values before it serves, and the"
                        " workload names the secret"
                    ),
                    confidence="high",
                    keys=list(stack.startup_values),
                )
            )
        for module in stack.missing_dependencies:
            # The name comes from the source of the application, so it is
            # checked before it ever reaches a command line.
            command = (
                f"npm install {module} --save"
                if stack.language == "node" and PACKAGE_NAME.match(module)
                else ""
            )
            options.append(
                Suggestion(
                    id=f"declare:{module}",
                    kind="repository",
                    title=(
                        f"declare {module} in the manifest of the application and"
                        " build the image again"
                    ),
                    reason=(
                        "the source requires it and the manifest does not declare it,"
                        " so the container exits at once"
                    ),
                    confidence="high",
                    command=command,
                )
            )
        if stack.health_limiter:
            options.append(
                Suggestion(
                    id="health_limiter",
                    kind="repository",
                    title=(
                        "serve the health route outside the rate limiter, so the"
                        " probes do not exhaust its budget"
                    ),
                    reason=(
                        "the probes come from the node, so they share the budget of"
                        " the limiter with every pod on it"
                    ),
                    confidence="medium",
                )
            )
        for finding in findings:
            if finding.status == "applied":
                # A step that was taken is not offered again.
                continue
            for action in build_actions(
                finding,
                namespace=plan.request.namespace,
                service_name=plan.request.service_name,
                deployment_name=plan.request.service_name,
            ):
                options.append(
                    Suggestion(
                        id=action.id,
                        kind="cluster",
                        action=action.kind,
                        title=action.description,
                        reason=f"the finding {finding.signature} is open",
                        confidence="medium",
                    )
                )
        return options

    def suggestion(
        self, plan: DeploymentPlan, findings: Sequence[Finding] = ()
    ) -> list[Suggestion]:
        """Ask the model which of the steps to take first.

        The model ranks the steps the agent built and explains them. A
        step it names that the agent does not know is dropped, so the
        list never carries a command of the model.
        """
        options = self.suggestion_options(plan, findings)
        if not options:
            return []
        if not self._llm.available:
            # The model is optional: without it the agent still knows the
            # steps, and it offers them in the order of the evidence.
            return options
        payload = {
            "plan": {
                "id": plan.id,
                "stack": plan.stack.model_dump(),
                "findings": list(plan.findings),
            },
            "findings": [
                {"signature": finding.signature, "summary": finding.summary}
                for finding in findings
            ],
            "options": [option.model_dump() for option in options],
        }
        result = self._llm.complete_json(
            system=SUGGESTION_SYSTEM,
            payload=payload,
            instruction=SUGGESTION_INSTRUCTION
            + extra_instruction(plan.request.extra_prompts),
        )
        # The trail says which prompts ranked the steps and what the call
        # cost, so the ranking can be compared with the next one.
        self._audit.record(
            "model.suggestion",
            plan_id=plan.id,
            prompt_version=prompt_version(),
            usage=self._llm.last_call,
            options=len(options),
            answered=bool(result),
        )
        return self._rank_options(options, result)

    def _rank_options(
        self, options: Sequence[Suggestion], result: Any
    ) -> list[Suggestion]:
        """Return the options in the order the model recommends.

        The model may only reorder the list the agent built. An option it
        names that the agent does not know is dropped, and an option it
        does not mention keeps its place at the end.
        """
        if not isinstance(result, Mapping):
            return list(options)
        entries = result.get("suggestions")
        if not isinstance(entries, list):
            return list(options)
        by_id = {option.id: option for option in options}
        ranked: list[Suggestion] = []
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            option = by_id.get(str(entry.get("action") or "").strip())
            if option is None or any(option.id == item.id for item in ranked):
                continue
            confidence = str(entry.get("confidence") or "").strip().lower()
            if confidence not in {"high", "medium", "low"}:
                confidence = option.confidence
            reason = str(entry.get("reason") or "").strip()
            ranked.append(
                option.model_copy(
                    update={
                        "confidence": confidence,
                        "reason": reason or option.reason,
                    }
                )
            )
        for option in options:
            if not any(option.id == item.id for item in ranked):
                ranked.append(option)
        return ranked

    def apply_secret(
        self, plan: DeploymentPlan, values: Mapping[str, str], approver: str
    ) -> str:
        """Create the secret that holds the values the application reads.

        The values are written to a file only the owner can read, the
        secret is rendered from that file and applied, and both files are
        removed. The values never reach the arguments of a process, the
        plan, the job record or the audit log.
        """
        if not (approver or "").strip():
            raise PermissionError("the secret needs an approver")
        if self._kube is None:
            raise RuntimeError("Kubernetes client is not configured")
        # A value that lives in Azure Key Vault is synced by the driver,
        # so it is not a value of the operator and it is not in the secret.
        referenced = {reference.name for reference in plan.key_vault_references}
        keys = [
            key for key in plan.stack.startup_values if key not in referenced
        ]
        # A value the operator supplied that the plan does not name is a
        # value the application reads, so the plan records it and the
        # workload reads it too.
        extra = [
            key
            for key in values
            if key
            and key not in keys
            and key not in referenced
            and (values.get(key) or "").strip()
        ]
        declared = self.declare_values(plan, extra) if extra else []
        keys = [
            key for key in plan.stack.startup_values if key not in referenced
        ]
        if not keys:
            raise ValueError(
                "the application reads no value, so it needs no secret"
            )
        # Only the values the plan names are taken. A value the operator
        # sent that the application does not read is left out, so the
        # secret holds exactly what the workload asks for.
        supplied = {
            key: values[key]
            for key in keys
            if (values.get(key) or "").strip()
        }
        if not supplied:
            raise ValueError("no value was supplied, so there is nothing to create")
        absent = missing_keys(keys, supplied)
        name = startup_secret_name(plan.request.service_name)
        namespace = plan.request.namespace
        values_file = write_values_file(supplied)
        manifest_file: Path | None = None
        try:
            rendered = self._kube.run_admin(
                create_arguments(name, values_file), namespace=namespace
            )
            manifest_file = write_manifest_file(rendered)
            output = self._kube.run_admin(
                ["apply", "-f", str(manifest_file)], namespace=namespace
            )
        finally:
            values_file.unlink(missing_ok=True)
            if manifest_file is not None:
                manifest_file.unlink(missing_ok=True)
        # A container reads the values of a secret when it starts, so the
        # pods that are running keep the old ones. The workload is
        # restarted, and that restart is the action the allowlist holds
        # for a workload that has to read something new.
        assert_allowed_remediation("restart_rollout")
        restarted = False
        try:
            self._kube.run_admin(
                ["rollout", "restart", f"deployment/{plan.request.service_name}"],
                namespace=namespace,
            )
            restarted = True
        except KubernetesError:
            # The workload is not there yet, so there is nothing to
            # restart. The values are there when it starts.
            restarted = False
        # The log carries the names of the keys, never their values.
        self._audit.record(
            "secret.applied",
            plan_id=plan.id,
            secret=name,
            namespace=namespace,
            keys=sorted(supplied),
            absent=absent,
            declared=declared,
            restarted=restarted,
            approver=approver,
        )
        return {
            "secret": name,
            "namespace": namespace,
            "keys": sorted(supplied),
            "absent": absent,
            "declared": declared,
            "restarted": restarted,
            "output": output,
        }

    def publish(
        self, plan: DeploymentPlan, destination: Path, folder: str = ""
    ) -> Path:
        """Write the generated artifacts into a workspace repository checkout.

        Several teams share one workspace repository, so the artifacts of
        an application live in a folder of their own. The pipeline
        definition is published under the same path, so the pipeline
        finds the file it was created for.
        """
        root = destination / folder if folder else destination
        root.mkdir(parents=True, exist_ok=True)
        files = plan.artifacts.as_file_map()
        for relative, content in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        self._remove_stale(root, files)
        self._audit.record(
            "artifacts.published",
            plan_id=plan.id,
            folder=folder,
            files=sorted(plan.artifacts.as_file_map()),
        )
        return root

    def _remove_stale(self, root: Path, files: dict[str, str]) -> None:
        """Remove the files of an earlier plan that the new plan does not write.

        The agent owns the container file, the pipeline and the manifests,
        so a file of those paths that the plan does not hold is a leftover
        of an earlier publication. It would otherwise be applied to the
        cluster next to the artifacts of the new plan.
        """
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = str(path.relative_to(root))
            if relative in files:
                continue
            if not is_generated_path(relative):
                continue
            try:
                path.unlink()
            except OSError:
                continue

    # -- execution --------------------------------------------------------

    def execute(
        self,
        plan: DeploymentPlan,
        approver: str,
        wait: bool = False,
        timeout: int = 900,
        progress: Progress | None = None,
    ) -> DeploymentJob:
        """Create the pipeline, run it and record the outcome.

        With wait the command stays until the run completes, so the
        address it hands over is one that works.

        A progress that is given carries the phases of the run, so the
        reader of the portal watches the pipeline as it works.
        """
        if not approver:
            raise PermissionError("execution requires an approver")
        if self._ado is None:
            raise ConfigurationError(
                "the Azure DevOps client is not configured",
                hint=(
                    "Set AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT in the environment"
                    " file next to the command, and run 'deploy-agent doctor' to"
                    " see what the agent found."
                ),
            )

        self.register_plan(plan)
        repository = self._workspace_repository(plan.request)
        # The definition lives in the folder of the application inside the
        # workspace repository, which is where publish wrote it.
        workspace_folder = plan.request.workspace_folder
        if progress is not None:
            progress.add_phase("create the pipeline")
            progress.start("create the pipeline")
        pipeline = self._ado.create_pipeline(
            name=plan.request.pipeline_name or f"deploy-{plan.request.service_name}",
            folder=plan.request.pipeline_folder,
            yaml_path=f"{workspace_folder}/azure-pipelines.yaml",
            repository=repository,
        )
        pipeline_id = int(pipeline.get("id", 0))
        if progress is not None:
            progress.finish("create the pipeline", DONE)

        if progress is not None:
            progress.add_phase("run the pipeline")
            progress.start("run the pipeline")
        run = self._ado.run_pipeline(
            pipeline_id=pipeline_id,
            source_repository=self._source_repository(plan.request),
        )
        run_id = int(run.get("id", 0))
        if progress is not None:
            progress.finish("run the pipeline", DONE)

        # The model reviews the plan against the rules of the agent, and
        # its answer is advisory: the pipeline and the manifests are the
        # ones the generators wrote.
        advice, note = self.guidance(plan)
        suggestions = self.suggestion(plan)
        job = DeploymentJob(
            id=uuid.uuid4().hex[:12],
            plan_id=plan.id,
            status="pipeline_created",
            pipeline_id=pipeline_id,
            run_id=run_id,
            approved_by=approver,
            approved_at=utc_now(),
            extra={
                "mode": "cloud",
                "target": "cloud",
                "guidance": advice,
                "guidance_note": note,
                # The version of the prompts and the price of the call,
                # so a reader of the record can tell which prompts
                # answered and what they cost.
                "prompt_version": prompt_version(),
                "usage": self._llm.last_call,
                "suggestions": [item.model_dump() for item in suggestions],
                "context": self._settings.cloud.context,
                "kubeconfig": self._settings.cloud.kubeconfig or "",
                "namespace": plan.request.namespace,
                "service": plan.request.service_name,
            },
        )
        if progress is not None:
            # The progress travels with the job, so a reader that holds
            # the job sees the phases and the log of the run.
            job.extra["progress"] = progress.as_dict()
        self.record_job(job)
        self._audit.record(
            "job.approved",
            job_id=job.id,
            plan_id=plan.id,
            approver=approver,
            pipeline_id=pipeline_id,
            run_id=run_id,
        )
        if wait:
            job = self.wait_for_build(job, timeout=timeout)
        return job

    def wait_for_build(
        self,
        job: DeploymentJob,
        timeout: int = 900,
        interval: int = 10,
        progress: Progress | None = None,
    ) -> DeploymentJob:
        """Poll the build until it completes or the timeout expires.

        A progress that is given is told about the state of the build, so
        the reader of the portal sees the run while it works.
        """
        if self._ado is None:
            raise RuntimeError("Azure DevOps client is not configured")
        deadline = time.monotonic() + timeout
        last_status = ""
        while time.monotonic() < deadline:
            if job.build_id is not None:
                build = self._ado.get_build(job.build_id)
                job.build_status = build.get("status", "")
                job.build_result = build.get("result", "")
            else:
                run = self._ado.get_run(job.pipeline_id, job.run_id)
                job.build_status = run.get("state", "")
                job.build_result = run.get("result", "")
            job.updated_at = utc_now()
            if progress is not None and job.build_status != last_status:
                last_status = job.build_status
                progress.note(f"the build is {job.build_status or 'running'}")
            if job.build_status == "completed":
                job.status = "deployed" if job.build_result == "succeeded" else "failed"
                if job.status == "deployed":
                    self._confirm_live_url(job)
                self._audit.record(
                    "build.completed",
                    job_id=job.id,
                    status=job.build_status,
                    result=job.build_result,
                )
                self.record_job(job)
                return job
            time.sleep(interval)
        job.status = "failed"
        job.updated_at = utc_now()
        self.record_job(job)
        return job

    def start_execute(
        self, plan: DeploymentPlan, approver: str, timeout: int = 900
    ) -> DeploymentJob:
        """Create the pipeline, run it and watch the build in the background.

        The build runs in Azure DevOps and the reader of the portal
        watches it here: the job comes back as soon as the run is
        started, and the phases of the run are read while it works.
        """
        if not approver:
            raise PermissionError("execution requires an approver")
        if self._ado is None:
            raise ConfigurationError(
                "the Azure DevOps client is not configured",
                hint=(
                    "Set AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT in the environment"
                    " file next to the command, and run 'deploy-agent doctor'"
                    " to see what the agent found."
                ),
            )
        progress = Progress()
        progress.note("the deployment starts.")
        job = self.execute(plan, approver, wait=False, progress=progress)
        self._progress[job.id] = progress
        progress.add_phase("wait for the build")
        progress.start("wait for the build")
        job.extra["progress"] = progress.as_dict()
        snapshot = job.model_copy(deep=True)

        def worker() -> None:
            try:
                self.wait_for_build(job, timeout=timeout, progress=progress)
                worked = job.status == "deployed"
                progress.finish(
                    "wait for the build",
                    DONE if worked else FAILED,
                    "" if worked else job.build_result,
                )
                progress.finish_deployment(DONE if worked else FAILED)
                job.extra["progress"] = progress.as_dict()
                self.record_job(job)
            except Exception as error:
                self._fail_deployment(job.id, error, progress)

        thread = threading.Thread(
            target=worker, name=f"deploy-agent-{job.id}", daemon=True
        )
        self._workers[job.id] = thread
        thread.start()
        return snapshot

    def deploy_to_vm(
        self,
        plan: DeploymentPlan,
        approver: str,
        token: str = "",
        runner=None,
        dry_run: bool = False,
        url_timeout: float = 60.0,
    ) -> DeploymentJob:
        """Deploy an application to a virtual machine, after an approval.

        The image is built and pushed to a registry the machine can pull
        from, the compose file is copied to the machine and the container
        is started there. The machine is changed only after a person has
        approved the deployment.
        """
        if not approver:
            raise PermissionError("deployment requires an approver")
        if plan.request.target != "vm":
            raise ValueError("the plan was built for another deployment path")
        settings = self._settings.vm
        if not settings.host:
            raise ConfigurationError(
                "the virtual machine is not configured",
                hint=(
                    "Set DEPLOY_AGENT_VM_HOST, and DEPLOY_AGENT_VM_USER when the"
                    " account differs from the one of the shell, in the"
                    " environment file next to the command."
                ),
            )
        if not plan.request.image_registry:
            raise ConfigurationError(
                "the machine has to pull the image from a registry",
                hint=(
                    "Set DEPLOY_AGENT_VM_REGISTRY, or pass --registry with the"
                    " registry the machine pulls from."
                ),
            )

        # The plan is kept addressable, so the history of the deployment
        # names the service, the namespace and the source it went to.
        self.register_plan(plan)

        from .local import run_steps
        from .vm import compose_image, vm_steps

        client = VMClient(settings, runner=runner)
        work_dir = Path(tempfile.mkdtemp(prefix="deploy-agent-vm-"))
        source_root = self.checkout_source(plan.request, work_dir / "source", token)
        dockerfile = source_root / "Dockerfile.agent"
        dockerfile.write_text(plan.artifacts.dockerfile, encoding="utf-8")
        compose = work_dir / "compose.yaml"
        compose.write_text(
            plan.artifacts.files.get("vm/compose.yaml", ""), encoding="utf-8"
        )
        script = work_dir / "deploy.sh"
        script.write_text(plan.artifacts.files.get("vm/deploy.sh", ""), encoding="utf-8")

        image = compose_image(compose.read_text(encoding="utf-8"))
        if not image:
            raise ConfigurationError(
                "the plan carries no image for the machine",
                hint="Regenerate the plan and try again.",
            )

        # The deployment is under way, and the history says so: a reader
        # who opens the panel while the image is built sees the deployment
        # running, and not a gap where one should be.
        job = DeploymentJob(
            id=uuid.uuid4().hex[:12],
            plan_id=plan.id,
            status="planned" if dry_run else "running",
            approved_by=approver,
            approved_at=utc_now(),
            extra={
                "target": "vm",
                "host": settings.host,
                "service": plan.request.service_name,
            },
        )
        self.record_job(job)

        steps = vm_steps(
            client=client,
            image=image,
            source_root=source_root,
            dockerfile=dockerfile,
            compose=compose,
            script=script,
            service=plan.request.service_name,
        )
        if dry_run:
            # The commands are described and nothing is executed, so the
            # operator sees what the deployment would do.
            transcript = [
                {
                    "purpose": step.purpose,
                    "command": " ".join(step.command),
                    "returncode": 0,
                }
                for step in steps
            ]
            failures: list[str] = []
        else:
            transcript, failures = run_steps(steps, runner=runner)

        live_url = ""
        verified = False
        reason = ""
        if not failures and not dry_run:
            # The machine serves the application on its own port, so the
            # agent waits for it to answer before it hands over the
            # address.
            live_url = f"http://{settings.host}:{plan.stack.port}"
            verified, reason = wait_for_url(live_url, timeout=url_timeout)
        job.status = "planned" if dry_run else ("deployed" if not failures else "failed")
        job.live_url = live_url
        job.events = [
            f"{entry['purpose']}: {entry['command']}" for entry in transcript
        ]
        job.findings = [] if verified else ([
            Finding(
                id="live_url_not_live",
                signature="live_url_not_live",
                severity="warning",
                summary=(
                    f"The container was started, but {live_url} does not answer:"
                    f" {reason}."
                ),
                evidence=[reason] if reason else [],
                proposed_actions=[],
                status="open",
            )
        ] if live_url else [])
        job.extra = {
            "target": "vm",
            "host": settings.host,
            "image": image,
            "directory": settings.directory,
        }
        self._audit.record(
            "deployment.vm",
            plan_id=plan.id,
            job_id=job.id,
            host=settings.host,
            image=image,
            approver=approver,
            status=job.status,
            failures=failures[:5],
        )
        self.record_job(job)
        return job

    def deploy_local(
        self,
        plan: DeploymentPlan,
        approver: str = "local",
        namespace: str = "",
        cluster: str = "",
        port: int = 0,
        kubeconfig: str = "",
        context: str = "",
        dry_run: bool = False,
        token: str = "",
        rollout_timeout: int = 180,
        url_timeout: float = 60.0,
        job_id: str = "",
        progress: Progress | None = None,
        on_started: Any = None,
    ) -> DeploymentJob:
        """Build the image, publish it and apply the manifests on this machine.

        The local path runs against the cluster of the machine that runs
        the agent, so the command line and the portal deploy through the
        same steps. The job records every command, so a failure can be
        read without repeating the deployment.

        A job that is given an identifier, a progress and a callback
        belongs to a deployment that a portal started: the identifier is
        the one the reader waits for, the progress carries the phases
        and the log of the run, and the callback says that the
        deployment is under way.
        """
        from .local import local_steps, port_forward_command, run_steps

        if plan.request.target != "local":
            raise ConfigurationError(
                f"the plan was built for the {plan.request.target} path",
                hint=(
                    "the local path deploys a plan built with --target local."
                    " Regenerate the plan and try again."
                ),
            )
        # The plan is kept addressable, so the history of the deployment
        # names the service, the namespace and the source it went to.
        self.register_plan(plan)

        request = plan.request
        namespace = namespace or request.namespace or self._settings.local.namespace
        service = request.service_name
        cluster = cluster or self._settings.local.cluster
        port = port or self._settings.local.port
        kubeconfig = (
            kubeconfig or request.kubeconfig or self._settings.local.kubeconfig or ""
        )
        bound = self.bound_to(context=context or request.context, kubeconfig=kubeconfig)
        context = self._resolve_local_context(context or request.context, bound)
        image = self.local_image_reference(plan)
        if not image:
            raise ConfigurationError(
                "the plan carries no image reference",
                hint="Regenerate the plan with 'deploy-agent plan' and try again.",
            )

        if not dry_run:
            code, output = bound.kubernetes.probe(["get", "nodes"], context=context)
            if code != 0:
                if not context:
                    raise ConfigurationError(
                        "no kubeconfig context was found",
                        hint=(
                            "kubectl could not read a kubeconfig, so the target cluster "
                            "is unknown. Check that KUBECONFIG points at a real file, "
                            "that the cluster exists, and that the context kubectl "
                            "selects is the one kind created."
                        ),
                    )
                raise ConfigurationError(
                    "the local cluster cannot be reached",
                    hint=(
                        "kubectl could not list the nodes of the context "
                        f"'{context}': {output[:200]}. Create the cluster "
                        "with ./scripts/setup_local_registry.sh, or point the command "
                        "at another context with --context."
                    ),
                )

        # The deployment is under way, and the history says so: a reader
        # who opens the panel while the image is building sees the
        # deployment running, and not a gap where one should be.
        job = DeploymentJob(
            id=job_id or uuid.uuid4().hex[:12],
            plan_id=plan.id,
            status="planned" if dry_run else "running",
            approved_by=approver,
            approved_at=utc_now(),
            extra={
                "mode": "local",
                "target": "local",
                "namespace": namespace,
                "service": service,
            },
        )
        if progress is not None:
            # The progress travels with the job, so a reader that holds
            # the job sees the phases and the log of the run.
            job.extra["progress"] = progress.as_dict()
        self.record_job(job)
        if on_started is not None:
            on_started(job)

        if progress is not None:
            # Reading the source takes time, and the reader watches the
            # deployment, so the phase is named before it starts.
            progress.add_phase("read the source")
            progress.start("read the source")
        source_root = self._local_source_root(plan, token)
        if progress is not None:
            progress.finish("read the source", DONE)
        dockerfile = source_root / "Dockerfile.agent"
        dockerfile.write_text(plan.artifacts.dockerfile, encoding="utf-8")
        # The context of the build is the source folder, so the file that
        # keeps the credentials out of the image sits beside the
        # container file. Docker reads the file that is named after the
        # container file first.
        ignore = source_root / "Dockerfile.agent.dockerignore"
        ignore.write_text(
            plan.artifacts.files.get(".dockerignore", ""), encoding="utf-8"
        )
        nginx = plan.artifacts.files.get(NGINX_CONFIG, "")
        if nginx:
            (source_root / NGINX_CONFIG).write_text(nginx, encoding="utf-8")
        work_dir = Path(tempfile.mkdtemp(prefix="deploy-agent-local-"))
        if progress is not None:
            progress.add_phase("publish the artifacts")
            progress.start("publish the artifacts")
        self.publish(plan, work_dir)
        if progress is not None:
            progress.finish("publish the artifacts", DONE)
        manifests = work_dir / "k8s"

        steps = local_steps(
            image=image,
            source_root=source_root,
            dockerfile=dockerfile,
            manifests=manifests,
            namespace=namespace,
            service=service,
            cluster=cluster,
            context=context,
            registry=request.image_registry,
            rollout_timeout=rollout_timeout,
        )

        if progress is not None:
            # Every phase of the deployment is named before the first
            # one runs, so the reader sees the whole of the run and not
            # only the part that already happened.
            for step in steps:
                progress.add_phase(step.purpose, " ".join(step.command))

        transcript: list[dict] = []
        failures: list[str] = []
        if dry_run:
            transcript = [
                {"purpose": step.purpose, "command": " ".join(step.command)}
                for step in steps
            ]
        else:
            transcript, failures = run_steps(steps, progress=progress)

        healthy = not failures
        live_url = ""
        verified = False
        reason = ""
        tunnel = 0
        local_url = ""
        public = ""
        public_verified = False
        public_reason = ""
        if healthy and not dry_run:
            # The workload is only reachable through a tunnel, so the
            # agent opens it and waits for the application to answer. The
            # address it hands over is one that works.
            local_url = f"http://localhost:{port}"
            live_url = local_url
            if progress is not None:
                progress.add_phase("open the tunnel to the workload")
                progress.start("open the tunnel to the workload")
            tunnel, reason = self._open_tunnel(service, namespace, port, context)
            if progress is not None:
                progress.finish(
                    "open the tunnel to the workload",
                    DONE if tunnel else FAILED,
                    "" if tunnel else reason,
                )
            if tunnel:
                if progress is not None:
                    progress.add_phase("wait for the application to answer")
                    progress.start("wait for the application to answer")
                verified, reason = wait_for_url(local_url, timeout=url_timeout)
                if progress is not None:
                    progress.finish(
                        "wait for the application to answer",
                        DONE if verified else FAILED,
                        "" if verified else reason,
                    )
                # An ngrok tunnel carries the same port to the internet, so
                # the public address is the one a colleague can open. It
                # is handed over only when the application answers on it,
                # and the local address is kept when it does not.
                public = public_url(
                    local_port=port, api_port=self._settings.ngrok.api_port
                )
                if public:
                    if progress is not None:
                        progress.add_phase("prove the public address")
                        progress.start("prove the public address")
                    public_verified, public_reason = wait_for_url(
                        public, timeout=min(url_timeout, 20.0)
                    )
                    if progress is not None:
                        progress.finish(
                            "prove the public address",
                            DONE if public_verified else FAILED,
                            "" if public_verified else public_reason,
                        )
                    if public_verified:
                        # The public address is the one the agent hands
                        # over, so the deployment is proved by it.
                        live_url = public
                        verified = True
            else:
                # The tunnel carries the address, so a tunnel that did not
                # open leaves the port to whoever holds it. Another
                # deployment may answer there, so the address is not handed
                # over and the reason is reported instead.
                live_url = ""
        # The model reviews the plan against the rules of the agent, and
        # its answer is advisory: it changes nothing that is deployed. A
        # failed deployment is reviewed as well, because the plan is
        # what the deployment was built from, and the review says what
        # it missed.
        advice, note = self.guidance(plan) if not dry_run else ("", "")
        findings = self._live_url_findings(
            verified, live_url, reason, port, public, public_reason
        )
        suggestions = self.suggestion(plan, findings)
        job.status = "planned" if dry_run else ("deployed" if healthy else "failed")
        job.build_status = "completed"
        job.build_result = "succeeded" if healthy else "failed"
        job.live_url = live_url
        job.events = [f"{entry['purpose']}: {entry['command']}" for entry in transcript]
        job.findings = findings
        job.extra = {
            "mode": "local",
            "target": "local",
            "image": image,
            "cluster": cluster,
            "context": context,
            "kubeconfig": kubeconfig,
            "namespace": namespace,
            "service": service,
            "port": port,
            "source": str(source_root),
            "steps": transcript,
            "failures": failures,
            "live_url_verified": verified,
            "guidance": advice,
            "guidance_note": note,
            # The version of the prompts and the price of the call,
            # so a reader of the record can tell which prompts
            # answered and what they cost.
            "prompt_version": prompt_version(),
            "usage": self._llm.last_call,
            "suggestions": [item.model_dump() for item in suggestions],
            "live_url_local": local_url,
            "live_url_public": public,
            "live_url_public_verified": public_verified,
            "port_forward_pid": tunnel,
            "port_forward": port_forward_command(
                service=service, namespace=namespace, port=port, context=context
            ),
        }
        if progress is not None:
            # The deployment is over: the progress says how it ended,
            # and the job carries it.
            progress.finish_deployment(DONE if healthy else FAILED)
            job.extra["progress"] = progress.as_dict()
        self._audit.record(
            "deployment.local",
            plan_id=plan.id,
            job_id=job.id,
            image=image,
            namespace=namespace,
            cluster=cluster,
            approver=approver,
            status=job.status,
            failures=failures[:5],
        )
        self.record_job(job)
        return job

    def start_deploy(
        self,
        plan: DeploymentPlan,
        approver: str = "local",
        **options: Any,
    ) -> DeploymentJob:
        """Start a deployment on this machine and return its job at once.

        The reader of the portal watches a deployment while it happens,
        so the job comes back as soon as the deployment is under way and
        the deployment goes on in a thread of its own. A deployment that
        cannot start at all fails here, so the reason reaches the reader
        before a progress that would never move is shown.
        """
        job_id = uuid.uuid4().hex[:12]
        progress = Progress()
        progress.note("the deployment starts.")
        started = threading.Event()
        outcome: dict[str, Any] = {}

        def announce(job: DeploymentJob) -> None:
            # The deployment is under way, so the reader may watch it.
            outcome["started"] = job.model_copy(deep=True)
            started.set()

        def worker() -> None:
            try:
                outcome["job"] = self.deploy_local(
                    plan,
                    approver,
                    job_id=job_id,
                    progress=progress,
                    on_started=announce,
                    **options,
                )
            except Exception as error:
                outcome["error"] = error
                self._fail_deployment(job_id, error, progress)
            finally:
                started.set()

        thread = threading.Thread(
            target=worker, name=f"deploy-agent-{job_id}", daemon=True
        )
        self._workers[job_id] = thread
        thread.start()
        # The deployment has to be under way before the job is handed
        # over. A deployment that cannot start fails here, and the
        # reason of it reaches the reader.
        started.wait(timeout=START_TIMEOUT)
        job = outcome.get("started")
        if job is None:
            # The deployment never started, so the reason of the failure
            # is the answer of the request. A deployment that started
            # and failed afterwards is answered by its job, which
            # carries the reason.
            error = outcome.get("error")
            if error is not None:
                raise error
            raise RuntimeError("the deployment did not start")
        self._progress[job.id] = progress
        return job

    def _fail_deployment(
        self, job_id: str, error: BaseException, progress: Progress | None = None
    ) -> None:
        """Record a deployment that failed while it ran.

        The job of the deployment exists already, so the reason of the
        failure is written into it: the reader sees a deployment that
        failed and not a progress that stopped for ever. The reason is
        redacted, so a credential never reaches the browser through it.
        """
        job = self._jobs.get(job_id)
        if job is None:
            # The deployment never started, so there is no job to
            # record. The reason travels to the reader as the failure
            # of the request itself.
            return
        reason = redact(f"{type(error).__name__}: {error}", credential_values())
        job.status = "failed"
        job.build_status = "failed"
        job.build_result = reason[:400]
        job.extra = dict(job.extra or {})
        job.extra["failures"] = [reason[:300]]
        if progress is not None:
            progress.fail_running(reason[:300])
            progress.note("Failure: " + reason[:300], "error")
            progress.finish_deployment(FAILED)
            job.extra["progress"] = progress.as_dict()
        self._audit.record(
            "deployment.failed",
            job_id=job.id,
            plan_id=job.plan_id,
            reason=reason[:200],
        )
        self.record_job(job)

    def _live_url_findings(
        self,
        verified: bool,
        live_url: str,
        reason: str,
        port: int,
        public: str = "",
        public_reason: str = "",
    ) -> list[Finding]:
        """Return the finding that describes an address that was not proved.

        A deployment hands over an address only when the application
        answers on it. When it does not, the reason is named, so the
        reader knows what to look at. A public address that did not answer
        is part of the evidence, because it is the address the reader
        would try first.
        """
        if verified:
            return []
        if live_url:
            summary = (
                f"The workload was deployed, but {live_url} does not answer:"
                f" {reason}. The application may still be starting, or it may"
                " have exited."
            )
        elif reason:
            summary = (
                "The workload was deployed, but the tunnel to it did not open:"
                f" {reason}. Another deployment may hold the port {port}, so no"
                " address is handed over."
            )
        else:
            return []
        evidence = [reason] if reason else []
        if public and public_reason:
            evidence.append(f"{public} did not answer: {public_reason}")
        return [
            Finding(
                id="live_url_not_live",
                signature="live_url_not_live",
                severity="warning",
                summary=summary,
                evidence=evidence,
                proposed_actions=[],
                status="open",
            )
        ]

    def _open_tunnel(
        self, service: str, namespace: str, port: int, context: str
    ) -> tuple[int, str]:
        """Open the tunnel to the workload and return its process id.

        The tunnel is owned by the agent, so the address it hands over
        works at the moment it hands it over.
        """
        return self._kube.port_forward(
            service,
            namespace,
            local_port=port,
            remote_port=80,
            context=context,
        )

    def _resolve_local_context(self, requested: str, bound: "DeploymentAgent") -> str:
        """Choose the kubeconfig context of a local deployment.

        An explicit request wins. A configured context is used only when
        the kubeconfig really holds it, so an example value never reaches
        kubectl. Otherwise the context kubectl uses by default is taken,
        which is the one a fresh kind cluster selects.
        """
        if requested:
            return requested
        configured = self._settings.local.context.strip()
        if configured and configured in bound.kubernetes.contexts():
            return configured
        return bound.kubernetes.current_context()

    def _local_source_root(self, plan: DeploymentPlan, token: str = "") -> Path:
        """Return a checkout of the application source the plan was built from.

        The provider of the plan decides which connector reads the source,
        so the local path deploys an application of Bitbucket and an
        application of GitHub in the same way.
        """
        request = plan.request
        if self._settings.repository.rebuild_image:
            # A change the agent made to the source is in the working
            # copy, so the image is built from it and the change reaches
            # the workload.
            working = self._working_copy_path(plan)
            if working.exists():
                return working
        if request.repository.provider == "local":
            return Path(request.repository.url).resolve()
        target = Path(tempfile.mkdtemp(prefix="deploy-agent-source-"))
        return self.checkout_source(request, target / "source", token)

    def local_image_reference(self, plan: DeploymentPlan) -> str:
        """Read the image reference out of the generated deployment manifest."""
        import yaml

        manifest = plan.artifacts.manifests.get("k8s/deployment.yaml", "")
        try:
            document = yaml.safe_load(manifest) or {}
        except yaml.YAMLError:
            return ""
        containers = (
            document.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [])
        )
        if containers:
            return str(containers[0].get("image", ""))
        return ""

    # -- observation ------------------------------------------------------

    def observe(
        self, job: DeploymentJob, token: str = "", log_tail: int = 500
    ) -> DeploymentJob:
        """Collect cluster signals and attach diagnosed findings.

        The logs of a failing container name the place in the code that
        failed. When the source of the application can be read, the code
        around that place is attached to the finding, so the developer
        sees the origin of the failure and not only the log.
        """
        if self._kube is None:
            raise RuntimeError("Kubernetes client is not configured")
        plan = self._plan_for(job)
        namespace = plan.request.namespace
        selector = f"app={plan.request.service_name}"

        states = self._kube.pod_states(namespace, selector)
        events = self._kube.events(namespace, selector)
        logs: list[str] = []
        for state in states:
            logs.append(
                self._kube.logs(namespace, state["name"], previous=True, tail=log_tail)
            )
            logs.append(self._kube.logs(namespace, state["name"], tail=log_tail))

        # The state of the rollout is read as well as the state of the
        # pods. A deployment that did not roll out has pods that run and
        # are not ready, and the pods alone do not say so.
        rollout = self._rollout_state(namespace, plan.request.service_name)

        findings = classify(
            states,
            events,
            logs,
            rollout=rollout,
            expected_port=int(plan.stack.port or 0),
        )
        for finding in findings:
            finding.evidence.extend(extract_error_lines(logs))
        findings.extend(self._secret_findings(plan, selector))

        sections = self._code_sections(plan, logs, token)
        if sections:
            findings.append(
                Finding(
                    id=finding_id("code_origin", sections[0]),
                    signature="code_origin",
                    severity="warning",
                    summary=(
                        "The logs name the place the failure starts. The code around"
                        " it is attached to this finding, and the advisory step"
                        " names the change that would fix it."
                    ),
                    evidence=sections,
                    proposed_actions=[],
                    status="open",
                    fix_scope="repository",
                )
            )
        advisory = self._advisory_summary(
            findings, logs, sections, plan.request.extra_prompts
        )
        if advisory:
            findings.append(
                Finding(
                    id="advisory-summary",
                    signature="advisory_summary",
                    severity="info",
                    summary=advisory,
                    evidence=[],
                    proposed_actions=[],
                    status="open",
                )
            )

        job.findings = findings
        job.events = list(events)
        if rollout:
            job.extra["rollout"] = rollout
        # The observation reads the workload as it is now, and the outcome
        # of the deployment is what happened before. A reader who sees a
        # failure above and a quiet observation below has to be told how
        # the two fit together.
        job.extra["observation_note"] = self._observation_note(
            job, states, findings, rollout
        )
        suggestions = self.suggestion(plan, findings)
        job.extra["suggestions"] = [item.model_dump() for item in suggestions]
        live_url = self._live_url(plan)
        if live_url:
            job.live_url = live_url
        job.updated_at = utc_now()
        self._audit.record(
            "job.observed",
            job_id=job.id,
            findings=[finding.signature for finding in findings],
            live_url=job.live_url,
        )
        self.record_job(job)
        return job

    def _observation_note(
        self,
        job: DeploymentJob,
        states: Sequence[dict[str, Any]],
        findings: Sequence[Finding],
        rollout: dict[str, Any] | None = None,
    ) -> str:
        """Say what the observation read and how it fits the deployment.

        The observation reads the workload as it is now, and the outcome
        of the deployment is what happened before. When the deployment
        failed while it waited and the pods run now, the two facts are
        not a contradiction: the workload recovered on its own, and the
        reader is told so. A workload that runs but did not roll out did
        not recover, and the note says that instead.
        """
        if findings:
            # The findings speak for themselves, and a note would only
            # repeat them.
            return ""
        pods = len(states)
        if not pods:
            read = (
                "The observation found no pod of the workload, so there was"
                " nothing to read: no state, no event and no log."
            )
        else:
            read = (
                "The observation read "
                + str(pods)
                + (" pod" if pods == 1 else " pods")
                + ", their events and their logs, and named no failure."
            )
        running = [
            state
            for state in states
            if str(state.get("phase", "")).lower() == "running"
        ]
        not_ready = [state for state in states if state.get("ready") is False]
        unfinished = _rollout_unfinished(rollout)
        if job.status == "failed":
            if unfinished:
                return read + (
                    " The deployment failed while it waited, and the rollout has"
                    " not finished now: " + _rollout_words(rollout) + "."
                )
            if not_ready:
                return read + (
                    " The deployment failed while it waited, and the workload runs"
                    " now, but " + str(len(not_ready)) + " of " + str(pods)
                    + " pods are not ready: the rollout is not finished."
                )
            if running:
                return read + (
                    " The deployment failed while it waited, and the workload"
                    " runs now: it recovered on its own."
                )
            return read + (
                " The deployment failed before, and the workload does not run now."
            )
        if job.status == "deployed":
            if not running:
                return read + (
                    " The deployment succeeded, and the workload does not run now."
                )
            words = _rollout_words(rollout) if rollout else ""
            if words:
                return read + (
                    " The deployment succeeded, and the workload runs now: "
                    + words
                    + "."
                )
            return read + (
                " The deployment succeeded, and the workload runs now."
            )
        if job.status == "remediated":
            if running and not not_ready:
                return read + (
                    " The deployment was repaired by a remediation, and the"
                    " workload runs now."
                )
            return read + (
                " The deployment was repaired, and the workload does not run now."
            )
        return read

    def _rollout_state(self, namespace: str, deployment: str) -> dict[str, Any]:
        """Return the rollout state of the deployment, if it can be read.

        A workload that runs outside a Kubernetes cluster has no rollout,
        and a cluster that refuses the call has nothing to say about it.
        Either way the observation carries on with what it can read.
        """
        reader = getattr(self._kube, "deployment_state", None)
        if reader is None:
            return {}
        try:
            state = reader(namespace, deployment)
        except Exception:
            return {}
        return dict(state or {})

    # -- remediation ------------------------------------------------------

    def propose_remediation(self, job: DeploymentJob) -> list[RemediationAction]:
        """Build allowlisted remediation actions for the open findings."""
        plan = self._plan_for(job)
        actions: list[RemediationAction] = []
        for finding in job.findings:
            if finding.status == "applied":
                continue
            actions.extend(
                build_actions(
                    finding,
                    namespace=plan.request.namespace,
                    service_name=plan.request.service_name,
                    deployment_name=plan.request.service_name,
                )
            )
        job.remediation = actions
        return actions

    def resolve_action(self, job: DeploymentJob, selector: str) -> RemediationAction:
        """Find the remediation action a selector names.

        The full identifier is the canonical way to select an action. The
        kind of the action is accepted as a shortcut, because the identifier
        carries a hash that nobody is meant to type by hand.
        """
        actions = job.remediation
        if not actions:
            # A job that was never observed carries no action yet. The
            # actions of its open findings are built now, so a step that
            # the reader chose can be applied without another round.
            actions = self.propose_remediation(job)
        if not actions:
            raise ValueError(
                "the job carries no remediation actions, so there is nothing to apply"
            )
        selector = (selector or "").strip()
        if not selector:
            raise ValueError("no remediation action was selected")
        exact = [action for action in actions if action.id == selector]
        if exact:
            return exact[0]
        by_kind = [action for action in actions if action.kind == selector]
        if len(by_kind) == 1:
            return by_kind[0]
        if len(by_kind) > 1:
            raise ValueError(
                f"the action kind '{selector}' matches {len(by_kind)} actions, so the"
                " full identifier is required"
            )
        raise ValueError(f"unknown remediation action: {selector}")

    def remediate(self, job: DeploymentJob, action_id: str, approver: str) -> DeploymentJob:
        """Execute one approved remediation action."""
        if not (approver or "").strip():
            raise PermissionError("remediation requires an approver")
        action = next((item for item in job.remediation if item.id == action_id), None)
        if action is None:
            raise ValueError(f"unknown remediation action: {action_id}")
        assert_allowed_remediation(action.kind)

        if self._kube is None:
            raise RuntimeError("Kubernetes client is not configured")
        plan = self._plan_for(job)
        output = self._run_action(action, plan.request.namespace)
        job.status = "remediated"
        job.updated_at = utc_now()
        for finding in job.findings:
            if finding.id and action.id.startswith(f"{finding.id}-"):
                finding.status = "applied"
        self._audit.record(
            "remediation.applied",
            job_id=job.id,
            action_id=action.id,
            kind=action.kind,
            approver=approver,
            output=output[:400],
        )
        self.record_job(job)
        return job

    def _run_action(self, action: RemediationAction, namespace: str) -> str:
        """Run the kubectl command of an action.

        A command that still holds a placeholder needs values that only the
        operator has, so it is reported instead of being run with a value
        that does not exist.
        """
        command = action.command.strip()
        if "<" in command and ">" in command:
            raise ConfigurationError(
                "the action needs values that only you can supply",
                hint=f"Run the command yourself with the real values: {command}",
            )
        outputs: list[str] = []
        for piece in command.split("&&"):
            piece = piece.strip()
            if not piece:
                continue
            arguments = _without_namespace(piece.removeprefix("kubectl ").split())
            output = self._kube.run_admin(arguments, namespace=namespace)
            if output:
                outputs.append(output)
        return "\n".join(outputs)

    # -- helpers ----------------------------------------------------------

    def _artifacts(
        self,
        dockerfile: str,
        pipeline_yaml: str,
        manifests: dict[str, str],
        files: dict[str, str] | None = None,
    ) -> Any:
        from .models import GeneratedArtifacts

        return GeneratedArtifacts(
            dockerfile=dockerfile,
            pipeline_yaml=pipeline_yaml,
            manifests=manifests,
            files=files or {},
        )

    def _vm_runtime(self) -> str:
        """Return the container runtime of the virtual machine path."""
        return self._settings.vm.runtime or "docker"

    def _image_reference(
        self, request: DeploymentRequest, image_repository: str, image_tag: str
    ) -> str:
        """Return the reference of the image of a deployment."""
        if request.image_registry:
            return f"{request.image_registry.rstrip('/')}/{image_repository}:{image_tag}"
        return f"{image_repository}:{image_tag}"

    def _workspace(self) -> str:
        """Return the Bitbucket workspace of the configuration."""
        settings = self._settings.bitbucket
        return settings.workspace if settings else DEFAULT_BITBUCKET_WORKSPACE

    def _bitbucket_client(self, token: str = "") -> BitbucketClient | None:
        """Return the client that reads Bitbucket source.

        A credential that travels with a request replaces the configured
        one for that request alone, and a credential that arrives without
        any configuration still works.
        """
        if not token:
            return self._bitbucket
        if self._bitbucket is not None:
            return self._bitbucket.with_token(token)
        settings = self._settings.bitbucket
        if settings is None:
            settings = BitbucketSettings(
                workspace=DEFAULT_BITBUCKET_WORKSPACE,
                repository="",
                app_password=token,
            )
        else:
            settings = replace(settings, app_password=token)
        return BitbucketClient(settings)

    def _with_default_branch(
        self, request: DeploymentRequest, token: str = ""
    ) -> DeploymentRequest:
        """Return the request with the branch the repository publishes.

        A team that pastes the address of its repository expects the
        agent to find the branch as well, so an empty branch is resolved
        with the branch the repository publishes by default. A branch
        that was stated is never changed.
        """
        repository = request.repository
        if repository.branch:
            return request
        branch = "main"
        if repository.provider != "local":
            try:
                reference = parse_repository_url(
                    repository.url,
                    default_owner=self._workspace(),
                )
            except ValueError:
                reference = None
            if reference is not None:
                outcome = self.check_repository(reference, token)
                if outcome.get("accessible"):
                    branch = str(outcome.get("branch") or "main")
                else:
                    # The branch is left open, so the clone follows the
                    # default branch of the remote and the branch it
                    # landed on is read from the checkout.
                    branch = ""
        return request.model_copy(
            update={
                "repository": repository.model_copy(update={"branch": branch})
            }
        )

    def check_repository(
        self,
        reference: RepositoryReference,
        token: str = "",
        branch: str = "",
    ) -> dict[str, Any]:
        """Check that a repository can be read with the given credential.

        The check is the pre-flight of the platform: it answers before any
        artifact is generated, so a wrong credential or a repository that
        does not exist is reported while it can still be corrected. It
        never prints the credential.
        """
        client: Any = None
        try:
            if reference.provider == "github":
                client = GitHubClient(token)
            else:
                client = self._bitbucket_client(token)
                if client is None:
                    return {
                        "accessible": False,
                        "branch": branch,
                        "reason": "Bitbucket credentials are not configured",
                    }
            resolved = branch or client.default_branch(
                reference.owner, reference.repository
            )
        except RepositoryAccessError as error:
            return {
                "accessible": False,
                "branch": branch,
                "reason": self._access_reason(str(error), client),
            }
        except Exception as error:  # noqa: BLE001 - the reason is reported
            return {
                "accessible": False,
                "branch": branch,
                "reason": self._access_reason(str(error), client),
            }
        return {"accessible": True, "branch": resolved, "reason": ""}

    def _access_reason(self, reason: str, client: Any) -> str:
        """Explain a refused read, and name the missing credential."""
        if getattr(client, "authenticated", True):
            return reason
        if "bitbucket" in str(client.__class__.__name__).lower():
            return (
                reason
                + " (no Bitbucket credential was configured or supplied; a private"
                " repository needs a token with the read scope)"
            )
        return reason

    def checkout_source(
        self,
        request: DeploymentRequest,
        destination: Path,
        token: str = "",
    ) -> Path:
        """Clone the source of a request into destination.

        The provider of the request decides which connector reads the
        source, so the same command deploys an application of Bitbucket
        and an application of GitHub.
        """
        if request.repository.provider == "local":
            return Path(request.repository.url).resolve()
        if request.repository.provider == "github":
            reference = parse_repository_url(request.repository.url)
            client = GitHubClient(token)
            return client.clone_repository(
                request.repository.branch,
                destination,
                owner=reference.owner,
                repository=reference.repository,
            )
        client = self._bitbucket_client(token)
        if client is None:
            raise ConfigurationError(
                "Bitbucket credentials are not configured",
                hint=(
                    "Set BITBUCKET_APP_PASSWORD in the shell or in a .env file next to the"
                    " command, then retry. Run 'deploy-agent doctor' to see what the agent"
                    " found."
                ),
            )
        target_workspace, target_repository = parse_repository_reference(request.repository.url)
        return client.clone_repository(
            request.repository.branch,
            destination,
            workspace=target_workspace,
            repository_slug=target_repository,
        )

    def _load_repository(
        self, request: DeploymentRequest, token: str = ""
    ) -> tuple[list[str], dict[str, str], Path | None, str, dict[str, str]]:
        workspace: Path | None = None
        if request.repository.provider == "local":
            root = Path(request.repository.url)
            files = [
                str(path.relative_to(root))
                for path in root.rglob("*")
                if path.is_file() and ".git" not in path.parts
            ]
            contents = self._read_contents(root, files, candidate_roots(files))
            return files, contents, None, "", git.head_commit(root)

        workspace = Path(tempfile.mkdtemp(prefix="deploy-agent-"))
        root = self.checkout_source(request, workspace / "source", token)
        files = [
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file() and ".git" not in path.parts
        ]
        contents = self._read_contents(root, files, candidate_roots(files))
        branch = ""
        if not request.repository.branch:
            # The clone followed the default branch of the remote, so the
            # branch it landed on is the branch the plan carries.
            branch = git.branch_of(root)
        # The commit of the checkout says which code the deployment builds.
        return files, contents, workspace, branch, git.head_commit(root)

    def _read_contents(
        self,
        root: Path,
        files: Sequence[str],
        app_roots: Sequence[str] = (),
    ) -> dict[str, str]:
        """Return the content of the files the detector reads.

        The manifest of an application is always read, and so is the code
        of the applications the repository holds: the modules the source
        requires and the values it reads at startup are found there.
        """
        contents: dict[str, str] = {}
        prefixes = tuple(f"{candidate.lower()}/" for candidate in app_roots if candidate)
        # An application that sits in the root of the repository is the
        # repository, so its source is read. A repository that keeps its
        # application in a folder of its own only reads the source of
        # that folder, and the detection scopes it afterwards.
        at_root = any(not candidate for candidate in app_roots)
        # Only the source of the stack the plan deploys is read, so a
        # helper of another language beside the application does not lend
        # its values to the application.
        suffixes = source_suffixes(files, app_roots)
        read = 0
        for relative in files:
            name = relative.split("/")[-1]
            lowered = relative.lower()
            in_app = at_root or any(lowered.startswith(prefix) for prefix in prefixes)
            known = name.lower() in READABLE_FILES or name.endswith(
                (".csproj", ".fsproj")
            )
            source = in_app and name.lower().endswith(suffixes)
            if not known and not source:
                continue
            if source:
                read += 1
                if read > MAX_SOURCE_FILES:
                    break
            path = root / relative
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if len(text) > MAX_SOURCE_LENGTH:
                continue
            contents[relative] = sanitise_for_model(text)
        return contents

    def _context_findings(self, files: Sequence[str]) -> list[str]:
        """Report the environment files that the repository carries.

        The build context excludes them, so a credential in one of them
        never reaches a layer of the image. The values they hold are the
        ones the application reads at startup, and they belong in a
        secret of the namespace.
        """
        carried = [
            path for path in files if path.split("/")[-1].startswith(".env")
        ]
        platform = [
            path
            for path in files
            if path.split("/")[-1] in PLATFORM_FILES
        ]
        findings: list[str] = []
        if carried:
            findings.append(
                "the repository carries "
                + ", ".join(carried[:4])
                + "; the build context excludes them, so the credentials in them"
                " never reach the image"
            )
        if platform:
            findings.append(
                "the repository carries the descriptor of another provider ("
                + ", ".join(sorted(platform)[:4])
                + "); the build context excludes them, so the credentials they"
                " hold never reach the image"
            )
        return findings

    def _validate(self, artifacts: Any, request: DeploymentRequest, stack: Any) -> list[str]:
        import yaml

        from .validation import (
            check_container_user,
            check_dockerfile,
            check_pipeline,
            check_secrets,
        )

        findings: list[str] = []
        for problem in check_dockerfile(artifacts.dockerfile):
            findings.append(problem)
        for problem in check_container_user(artifacts.dockerfile):
            findings.append(problem)
        if artifacts.pipeline_yaml:
            for problem in check_pipeline(artifacts.pipeline_yaml):
                findings.append(problem)
        for problem in check_secrets(artifacts.as_file_map()):
            findings.append(problem)
        for name, content in artifacts.manifests.items():
            try:
                parsed = yaml.safe_load(content)
            except yaml.YAMLError as error:
                findings.append(f"{name} is not valid YAML: {error}")
                continue
            if not isinstance(parsed, dict) or "kind" not in parsed:
                findings.append(f"{name} does not declare a Kubernetes kind")
        try:
            yaml.safe_load(artifacts.pipeline_yaml)
        except yaml.YAMLError as error:
            findings.append(f"azure-pipelines.yaml is not valid YAML: {error}")

        if "__" in artifacts.pipeline_yaml:
            findings.append("pipeline definition still contains unresolved placeholders")
        for module in stack.missing_dependencies:
            findings.append(
                f"the source requires {module!r}, which the manifest does not"
                " declare; the container will not start"
            )
        if stack.app_root:
            findings.append(
                f"the application is in {stack.app_root}/, so the image builds"
                " that folder of the repository"
            )
        if stack.other_apps:
            findings.append(
                "the repository holds another application in "
                + ", ".join(f"{other}/" for other in stack.other_apps)
                + f", and this plan deploys {stack.app_root}/"
            )
        referenced = {reference.name for reference in request.key_vault_references}
        if stack.startup_values:
            plain = [key for key in stack.startup_values if key not in referenced]
            in_vault = [key for key in stack.startup_values if key in referenced]
            if plain:
                findings.append(
                    "the application reads "
                    + ", ".join(plain)
                    + " before it serves, so they belong in a secret named "
                    + f"{startup_secret_name(request.service_name)} in the namespace"
                    f" {request.namespace}"
                )
            if in_vault:
                findings.append(
                    "the application reads "
                    + ", ".join(in_vault)
                    + " before it serves, and they live in Azure Key Vault, so"
                    " the Key Vault CSI driver syncs them into the namespace and"
                    " the operator never types them"
                )
        for reference in request.key_vault_references:
            if reference.name not in stack.startup_values:
                findings.append(
                    f"the application does not read {reference.name}, so the"
                    " reference to the vault has no effect on the workload"
                )
            if not reference.client_id:
                findings.append(
                    f"the reference for {reference.name} names no client id, so"
                    " the driver uses the identity of the namespace itself; name"
                    " the client id when the namespace carries more than one"
                    " identity"
                )
        if stack.health_limiter:
            mount = (
                "in front of every route"
                if stack.health_limiter == "/"
                else f"mounted on {stack.health_limiter}"
            )
            findings.append(
                f"the health route {stack.health_path} is behind the rate limiter"
                f" {mount}; the probes come from the node, so they share its"
                " budget, and the pod is then restarted for the reason it was"
                " checked"
            )
        if not stack.health_path:
            findings.append(
                "the repository serves no health route, so the readiness probe"
                " checks that the port answers"
            )
        if stack.port_source == "the start command":
            findings.append(
                f"the start command listens on port {stack.port}, so the readiness"
                " probe checks that port and the service forwards to it"
            )
        if stack.runtime_needs_dev_dependencies:
            findings.append(
                "the start command runs a tool of the project that is a development"
                " dependency, so the development dependencies stay in the image; the"
                " container would start without the tool otherwise"
            )
        if stack.runtime_note:
            findings.append(stack.runtime_note)
        if stack.confidence == "low":
            findings.append("stack detection is uncertain; confirm the runtime and start command")
        elif not stack.start_command:
            findings.append(
                "no start command was detected in the repository; confirm the entry"
                " point before the image is built"
            )
        if request.target == "vm":
            if not self._settings.vm.host:
                findings.append(
                    "no machine is configured, so the deployment has no address"
                    " to reach"
                )
        elif request.target == "cloud" and not request.live_url_host:
            # Only the cloud path publishes an address of its own. The local
            # path reaches the application through the tunnel the agent
            # opens, so it needs no host, and the machine path reaches it
            # through the address of the machine.
            findings.append(
                "no host configured, so the deployment will not publish a live URL"
            )
        if request.target == "vm":
            # The machine path creates no pipeline, so it reads no
            # service connection. It does need a registry the machine
            # can pull the image from.
            if not request.image_registry:
                findings.append(
                    "the machine pulls the image from a registry, and none is"
                    " configured, so the deployment cannot push the image"
                )
        elif request.target == "cloud":
            # Only the cloud path reads a service connection: the pipeline
            # checks the source out and applies the manifests through one.
            # The local path reads the source itself and applies the
            # manifests with kubectl, so it demands no connection at all.
            if not request.service_connections.source:
                findings.append(
                    "no source service connection is configured for checkout"
                )
            elif (
                request.repository.provider == "github"
                and "bitbucket" in request.service_connections.source.lower()
            ):
                findings.append(
                    "the source is a GitHub repository, so the pipeline needs a"
                    " GitHub service connection; the source connection is still"
                    f" named {request.service_connections.source!r}"
                )
            if not request.service_connections.cluster:
                findings.append(
                    "no Kubernetes service connection is configured for deployment"
                )
        return findings

    def _image_tag(self, plan_id: str) -> str:
        stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
        return f"{stamp}-{plan_id[:6]}"

    def _workspace_repository(self, request: DeploymentRequest) -> dict[str, Any]:
        """Coordinates of the repository that holds the pipeline definition.

        Azure DevOps reads the definition from this repository, so it is either
        an Azure Repos repository or a Bitbucket repository reachable through a
        Bitbucket Cloud service connection.
        """
        workspace = request.workspace_repository
        if workspace is None:
            raise ValueError("workspace_repository is required to create a pipeline")
        name = workspace.url.strip().rstrip("/")
        for prefix in ("https://", "http://"):
            name = name.removeprefix(prefix)
        name = name.removeprefix("dev.azure.com/")
        parts = [part for part in name.split("/") if part]
        if len(parts) >= 2:
            name = "/".join(parts[-2:])
        return {"id": "", "name": name, "type": request.workspace_repository_type}

    def _source_repository(self, request: DeploymentRequest) -> dict[str, Any]:
        if request.repository.provider == "github":
            reference = parse_repository_url(request.repository.url)
            return {
                "name": reference.slug,
                "type": "gitHub",
                "refName": request.repository.branch,
            }
        workspace, repository_slug = parse_repository_reference(request.repository.url)
        return {
            "name": f"{workspace}/{repository_slug}",
            "type": "bitbucket",
            "refName": request.repository.branch,
        }

    def _confirm_live_url(self, job: DeploymentJob, timeout: float = 60.0) -> None:
        """Wait for the address of the deployment to answer.

        The cloud path publishes the application through an ingress, so
        the address only answers once the controller and the name of the
        host are in place. An address that does not answer is reported
        as such and never handed over as if it were live.
        """
        plan = self._plans.get(job.plan_id)
        if plan is None:
            return
        url = self._live_url(plan)
        if not url:
            return
        job.live_url = url
        ok, reason = wait_for_url(url, timeout=timeout)
        job.extra["live_url_verified"] = ok
        if ok:
            return
        job.findings.append(
            Finding(
                id="live_url_not_live",
                signature="live_url_not_live",
                severity="warning",
                summary=(
                    f"The pipeline succeeded, but {url} does not answer: {reason}."
                    " The ingress controller or the name of the host may not be"
                    " in place yet."
                ),
                evidence=[reason] if reason else [],
                proposed_actions=[],
                status="open",
            )
        )

    def _live_url(self, plan: DeploymentPlan) -> str:
        host = plan.request.live_url_host
        if host and self._kube is not None:
            ingress_host = self._kube.ingress_host(plan.request.namespace, plan.request.service_name)
            host = ingress_host or host
        if not host:
            return ""
        if host.startswith("http"):
            return host
        return f"https://{host}"

    def _code_sections(
        self, plan: DeploymentPlan, logs: Sequence[str], token: str = ""
    ) -> list[str]:
        """Return the code around the places the logs named.

        The checkout of the plan is gone by the time the workload is
        observed, so the source is read again for the observation. A
        source that cannot be read is not an error: the observation
        reports what the cluster says.
        """
        references = extract_code_references(logs)
        if not references:
            return []
        workspace = Path(tempfile.mkdtemp(prefix="deploy-agent-source-"))
        try:
            root = self.checkout_source(plan.request, workspace / "source", token)
        except Exception:  # noqa: BLE001 - the observation continues
            self._cleanup(workspace)
            return []
        try:
            return self._read_code_sections(root, references)
        finally:
            self._cleanup(workspace)

    def _read_code_sections(
        self, root: Path, references: Sequence[tuple[str, int]]
    ) -> list[str]:
        """Return the lines around every place the logs named."""
        sections: list[str] = []
        for path, line in references:
            relative = path
            for prefix in ("/app/", "./"):
                if relative.startswith(prefix):
                    relative = relative[len(prefix) :]
                    break
            candidate = root / relative
            if not candidate.is_file():
                candidate = root / Path(relative).name
            if not candidate.is_file():
                continue
            try:
                content = candidate.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            if not content:
                continue
            start = max(1, line - 2)
            end = min(len(content), line + 2)
            excerpt = "\n".join(
                f"{number:>4} {content[number - 1]}" for number in range(start, end + 1)
            )
            sections.append(f"{relative}:{line}\n{excerpt}")
        return sections

    def _advisory_summary(
        self,
        findings: Sequence[Finding],
        logs: Sequence[str],
        code_sections: Sequence[str] = (),
        extra: Sequence[str] = (),
    ) -> str:
        if not self._llm.available or not findings:
            return ""
        payload = {
            "findings": [
                {"signature": finding.signature, "summary": finding.summary}
                for finding in findings
            ],
            "log_excerpt": "\n".join(str(entry) for entry in logs)[:8000],
        }
        if code_sections:
            payload["code"] = list(code_sections)[:3]
        result = self._llm.complete_json(
            system=TROUBLESHOOTING_SYSTEM,
            payload=payload,
            instruction=TROUBLESHOOTING_INSTRUCTION + extra_instruction(extra),
        )
        if not result:
            return ""
        return str(result.get("summary", ""))[:600]

    def _plan_for(self, job: DeploymentJob) -> DeploymentPlan:
        plan = self._plans.get(job.plan_id)
        if plan is None:
            raise ConfigurationError(
                f"the plan of the job is not loaded: {job.plan_id}",
                hint=(
                    "Pass --plan with the plan file the job was built from, so the "
                    "target namespace and service are known."
                ),
            )
        return plan

    def register_plan(self, plan: DeploymentPlan) -> None:
        """Keep a plan addressable for later observation and remediation."""
        self._plans[plan.id] = plan

    def record_job(self, job: DeploymentJob) -> DeploymentJob:
        """Keep a job addressable and write it to the ledger.

        The ledger is the history of the agent. It survives the process
        that ran the deployment, so the portal shows what happened even
        after a restart.
        """
        self._jobs[job.id] = job
        self._write_ledger(job)
        return job

    def _write_ledger(self, job: DeploymentJob) -> None:
        """Write the state of a deployment to the ledger.

        The ledger is a convenience for the portal and the command line.
        A disk that cannot be written must not stop a deployment, so the
        failure is recorded in the audit trail and the deployment goes on.
        """
        try:
            record = self._record_for(job)
        except Exception:
            # The history is not the deployment, so a row that cannot be
            # built never stops the run that is being recorded.
            return
        try:
            self._ledger.record(record)
        except OSError as error:
            self._audit.record(
                "deployment.ledger_failed",
                job_id=job.id,
                reason=str(error)[:200],
            )

    def _record_for(self, job: DeploymentJob) -> DeploymentRecord:
        """Return the ledger row of a deployment.

        The row carries the state of the workload and the inputs of the
        plan, and it carries no value of the application and no
        credential.
        """
        plan = self._plans.get(job.plan_id)
        request = plan.request if plan else None
        extra = job.extra or {}
        target = str(extra.get("target") or (request.target if request else "cloud"))
        if target not in {"local", "cloud", "vm"}:
            target = "cloud"
        failures = extra.get("failures") or []
        error = "; ".join(str(item) for item in failures)
        if not error and job.status == "failed":
            error = job.build_result or "the deployment failed"
        live_url = job.live_url or str(extra.get("live_url_public") or "")
        verified = bool(
            extra.get("live_url_verified") or extra.get("live_url_public_verified")
        )
        inputs: dict[str, Any] = {}
        if request is not None:
            inputs = {
                "service_name": request.service_name,
                "namespace": request.namespace,
                "target": request.target,
                "container_port": request.container_port,
                "image_repository": request.image_repository,
                "image_registry": request.image_registry,
                "live_url_host": request.live_url_host,
                "repository": request.repository.url,
                "provider": request.repository.provider,
                "branch": request.repository.branch,
                "environment": request.environment,
                "repository_change_target": request.repository_change_target,
                "extra_prompts": list(request.extra_prompts),
                "workspace_path": request.workspace_path,
                "workspace_repository": (
                    request.workspace_repository.url if request.workspace_repository else ""
                ),
            }
        return DeploymentRecord(
            id=job.id,
            plan_id=job.plan_id,
            service=request.service_name if request else str(extra.get("service") or ""),
            namespace=request.namespace if request else str(extra.get("namespace") or ""),
            target=target,
            status=job.status,
            build_status=job.build_status,
            build_result=job.build_result,
            live_url=live_url,
            live_url_verified=verified,
            repository=request.repository.url if request else "",
            provider=request.repository.provider if request else "",
            branch=request.repository.branch if request else "",
            environment=(
                request.environment if request else str(extra.get("environment") or "")
            ),
            approver=job.approved_by,
            image=str(extra.get("image") or ""),
            commit_sha=plan.commit_sha if plan else "",
            commit_subject=plan.commit_subject if plan else "",
            error=error,
            created_at=job.created_at,
            updated_at=job.updated_at,
            duration_seconds=_duration_seconds(job.created_at, job.updated_at),
            events=list(job.events),
            findings=[item.model_dump() for item in job.findings],
            inputs=inputs,
        )

    def environment_plan(
        self,
        plan: DeploymentPlan,
        branch: str,
        token: str = "",
    ) -> DeploymentPlan:
        """Build the plan of the environment of a branch.

        The environment has its own namespace, its own address and its
        own pipeline, so the branch is tested without touching the
        production environment. The deployment of the environment still
        needs an approval of its own, and the approval of the change
        stays separate from it.
        """
        if not (branch or "").strip():
            raise ConfigurationError(
                "an environment needs a branch",
                hint=(
                    "Publish the change to a branch of the repository first, then"
                    " deploy that branch as its own environment."
                ),
            )
        service = plan.request.service_name
        slug = environment_slug(branch)
        request = plan.request.model_copy(deep=True)
        request.repository = plan.request.repository.model_copy(update={"branch": branch})
        request.environment = slug
        request.namespace = environment_namespace(service, branch)
        request.live_url_host = environment_host(
            service, branch, plan.request.live_url_host
        )
        request.pipeline_name = environment_pipeline_name(service, branch)
        request.workspace_path = f"{service}-{slug}"
        return self.plan(request, token)

    def _cleanup(self, workspace: Path | None) -> None:
        if workspace is None:
            return
        for path in sorted(workspace.rglob("*"), reverse=True):
            try:
                path.unlink() if path.is_file() else path.rmdir()
            except OSError:
                continue
        try:
            workspace.rmdir()
        except OSError:
            pass

    def digest(self, plan: DeploymentPlan) -> str:
        """Return a stable digest of the generated artifacts."""
        payload = json.dumps(plan.artifacts.as_file_map(), sort_keys=True).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()
