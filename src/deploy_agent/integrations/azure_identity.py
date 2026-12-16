"""Azure Resource Manager client for the identity of the workload.

The agent creates the objects a workload identity needs: the managed
identity, the federated credential that trusts the cluster, and the role
that lets the identity read the vault. Every call writes with PUT, so the
step can be run again without changing anything that already exists.

The credential of the agent travels in the body of the token request and
in the header of every call. It never reaches a plan, an artifact, the
audit trail or a log.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from ..config import AzureIdentitySettings
from ..errors import ConfigurationError

# The role that lets an identity read the secrets of a vault and nothing
# else. The identifier is the one Microsoft gives that role.
KEY_VAULT_SECRETS_USER = "4633458b-17de-408a-b874-0444c6b69b6d"

CLUSTER_API = "2024-02-01"
IDENTITY_API = "2023-01-31"
FEDERATED_API = "2023-01-31"
VAULT_API = "2023-07-01"
ROLE_API = "2022-04-01"


class AzureIdentityError(RuntimeError):
    """Raised when Azure Resource Manager refuses a request."""


class AzureIdentityClient:
    """Thin client over the Azure Resource Manager REST API."""

    def __init__(
        self,
        settings: AzureIdentitySettings,
        client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=120.0)
        self._access = ""

    @property
    def settings(self) -> AzureIdentitySettings:
        """The coordinates and the credential of the agent.

        The credential is in the settings, and the settings are never
        written to a plan, an artifact, the audit trail or a log.
        """
        return self._settings

    # -- the credential of the agent -------------------------------------

    def _token(self) -> str:
        """Return the access token of the credential of the agent.

        The secret of the credential travels in the body of the request,
        never in its address, so it reaches no log of a proxy.
        """
        if self._access:
            return self._access
        settings = self._settings
        try:
            response = self._client.post(
                f"{settings.login_url}/{settings.tenant_id}/oauth2/v2.0/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": settings.client_id,
                    "client_secret": settings.client_secret,
                    "scope": "https://management.azure.com/.default",
                },
            )
        except httpx.HTTPError as error:
            raise AzureIdentityError(
                "the token request failed: "
                f"{type(error).__name__}. Check the tenant, the client id and"
                " the secret of the credential in the environment."
            ) from error
        if response.status_code >= 400:
            raise AzureIdentityError(
                "the token request failed with "
                f"{response.status_code}: {response.text[:300]}"
            )
        try:
            token = str(response.json().get("access_token", ""))
        except ValueError as error:
            raise AzureIdentityError(
                "the token request returned no JSON. Check the login address"
                " of the environment."
            ) from error
        if not token:
            raise AzureIdentityError(
                "the token request returned no access token. Check the client"
                " id and the secret of the credential in the environment."
            )
        self._access = token
        return token

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._token()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            response = self._client.request(
                method, url, headers=headers, **kwargs
            )
        except httpx.HTTPError as error:
            raise AzureIdentityError(
                f"{method} {url} failed: {type(error).__name__}. Check the"
                " network connection and the subscription of the environment."
            ) from error
        if response.status_code >= 400:
            raise AzureIdentityError(
                f"{method} {url} failed with {response.status_code}:"
                f" {response.text[:400]}"
            )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as error:
            raise AzureIdentityError(
                f"{method} {url} returned a response that is not JSON."
            ) from error

    # -- the addresses of the resources ----------------------------------

    def _cluster_url(self) -> str:
        settings = self._settings
        if not settings.resource_group or not settings.cluster_name:
            raise ConfigurationError(
                "the AKS cluster of the workload identity is not configured",
                hint=(
                    "Set AZURE_RESOURCE_GROUP and AZURE_CLUSTER_NAME in the"
                    " environment file next to the command."
                ),
            )
        return (
            f"{settings.base_url}/subscriptions/{settings.subscription_id}"
            f"/resourceGroups/{settings.resource_group}/providers"
            "/Microsoft.ContainerService/managedClusters/"
            f"{settings.cluster_name}"
        )

    def _identity_url(self, name: str) -> str:
        settings = self._settings
        if not settings.resource_group:
            raise ConfigurationError(
                "the resource group of the managed identity is not configured",
                hint=(
                    "Set AZURE_RESOURCE_GROUP in the environment file next to"
                    " the command."
                ),
            )
        return (
            f"{settings.base_url}/subscriptions/{settings.subscription_id}"
            f"/resourceGroups/{settings.resource_group}/providers"
            "/Microsoft.ManagedIdentity/userAssignedIdentities/"
            f"{name}"
        )

    # -- the cluster ------------------------------------------------------

    def cluster(self) -> dict[str, Any]:
        """Return the AKS cluster the workload runs on."""
        return self._request(
            "GET", f"{self._cluster_url()}?api-version={CLUSTER_API}"
        )

    def oidc_issuer(self) -> str:
        """Return the issuer the cluster signs the tokens of a pod with.

        A cluster that signs no tokens cannot be trusted by a federated
        credential, and the agent says so instead of creating one.
        """
        cluster = self.cluster()
        properties = cluster.get("properties") or {}
        issuer = (properties.get("oidcIssuerProfile") or {}).get("issuerURL", "")
        if not issuer:
            raise AzureIdentityError(
                "the cluster signs no tokens for a workload identity: the OIDC"
                " issuer of the AKS is off. Turn it on in the cluster, with"
                " 'az aks update --enable-oidc-issuer'."
            )
        return str(issuer)

    def cluster_location(self) -> str:
        """Return the place the cluster stands in."""
        return str(self.cluster().get("location") or "")

    # -- the vault --------------------------------------------------------

    def vault_resource_id(self, vault_name: str) -> str:
        """Return the identifier of the vault, by its name."""
        settings = self._settings
        vaults = self._request(
            "GET",
            f"{settings.base_url}/subscriptions/{settings.subscription_id}"
            f"/providers/Microsoft.KeyVault/vaults?api-version={VAULT_API}",
        )
        for vault in vaults.get("value") or []:
            if str(vault.get("name", "")).lower() == vault_name.lower():
                return str(vault.get("id", ""))
        raise AzureIdentityError(
            f"the vault {vault_name} is not in the subscription of the"
            " environment."
        )

    # -- the objects of the identity --------------------------------------

    def ensure_managed_identity(
        self, name: str, location: str
    ) -> dict[str, Any]:
        """Create the managed identity of the workload, or read it.

        The call writes with PUT, so an identity that is already there is
        read and not changed.
        """
        return self._request(
            "PUT",
            f"{self._identity_url(name)}?api-version={IDENTITY_API}",
            json={"location": location, "properties": {}},
        )

    def ensure_federated_credential(
        self,
        identity_url: str,
        name: str,
        issuer: str,
        subject: str,
    ) -> dict[str, Any]:
        """Make the identity trust the cluster.

        The credential names the issuer of the cluster and the service
        account of the namespace, so a token of that pod is the only one
        the identity accepts.
        """
        address = identity_url
        if not address.startswith("http"):
            # The identifier of the identity is a path of the resource
            # manager, so the address of the service is built from it.
            address = f"{self._settings.base_url}{address}"
        return self._request(
            "PUT",
            f"{address}/federatedIdentityCredentials/{name}"
            f"?api-version={FEDERATED_API}",
            json={
                "properties": {
                    "issuer": issuer,
                    "subject": subject,
                    "audience": ["api://AzureADTokenExchange"],
                }
            },
        )

    def ensure_role_assignment(
        self,
        principal_id: str,
        scope: str,
        role_definition_id: str = KEY_VAULT_SECRETS_USER,
    ) -> dict[str, Any]:
        """Let the identity read the secrets of the vault, and nothing else.

        The name of the assignment is derived from the principal, the role
        and the scope, so the step can be run again without failing and
        without a second assignment.
        """
        settings = self._settings
        name = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"{principal_id}|{role_definition_id}|{scope}",
            )
        )
        return self._request(
            "PUT",
            f"{settings.base_url}/providers/Microsoft.Authorization"
            f"/roleAssignments/{name}?api-version={ROLE_API}",
            json={
                "properties": {
                    "roleDefinitionId": (
                        f"{settings.base_url}/providers/Microsoft.Authorization"
                        f"/roleDefinitions/{role_definition_id}"
                    ),
                    "principalId": principal_id,
                    "principalType": "ServicePrincipal",
                    "scope": scope,
                }
            },
        )
