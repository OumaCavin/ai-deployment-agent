"""Tests for the readings of the workload in the portal.

The deployment and the observation are two readings of the same workload:
the deployment says what the agent did, the observation says what the
cluster holds now. Neither of them takes the place of the other, and an
empty observation is said so instead of being printed as an empty array.
"""

from __future__ import annotations

import json

import pytest

from portal_harness import run_portal


def _run(tmp_path, body):
    """Run the portal script with a document that answers it."""
    try:
        return run_portal(tmp_path, body)
    except RuntimeError:
        pytest.skip("node is not installed")


def _answers(job, findings, actions):
    """Return the answers of the API for one deployment and its observation."""
    return (
        'globalThis.responses["/api/jobs"] = { body: ' + job + ' };\n'
        'globalThis.responses["/api/jobs/job1/observe"] = { body: { id: "job1",'
        ' status: "deployed", findings: ' + findings + ' } };\n'
        'globalThis.responses["/api/jobs/job1/remediation"] = { body: { actions: '
        + actions + ' } };\n'
        'globalThis.responses["/api/jobs/job1/suggestion"] = { body: { suggestions: [] } };'
    )


DEPLOYED = (
    "{"
    '  id: "job1",'
    '  status: "deployed",'
    '  live_url: "http://localhost:8080",'
    '  extra: { mode: "local", image: "hello-world:1", namespace: "apps",'
    '          cluster: "kind-deploy-agent", steps: [] }'
    "}"
)


def test_the_result_of_the_deployment_survives_the_observation(tmp_path):
    """The observation does not take the place of the deployment."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, "[]", "[]")
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          job: globalThis.elements["job-output"].textContent,
          findings: globalThis.elements["findings-output"].textContent,
          actions: globalThis.elements["remediation-output"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "the workload was deployed on the local cluster" in report["job"]
    assert "http://localhost:8080" in report["job"]
    assert "no finding" in report["findings"]
    assert "nothing to fix" in report["actions"]


def test_an_empty_observation_is_not_printed_as_an_empty_array(tmp_path):
    """A workload that behaves well says so, and not with brackets."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, "[]", "[]")
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          findings: globalThis.elements["findings-output"].textContent,
          actions: globalThis.elements["remediation-output"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "[]" not in report["findings"]
    assert "null" not in report["findings"]
    assert "[]" not in report["actions"]
    assert "null" not in report["actions"]


def test_a_finding_is_read_as_a_finding(tmp_path):
    """A finding carries its signature, its summary and its evidence."""
    findings = (
        "[{ signature: \"out_of_memory\", severity: \"error\","
        " summary: \"the container was killed for exceeding its limit\","
        " evidence: [\"the pod was restarted\"],"
        " proposed_actions: [\"raise the memory limit\"] }]"
    )
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, findings, "[]")
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          findings: globalThis.elements["findings-output"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "out_of_memory" in report["findings"]
    assert "the container was killed for exceeding its limit" in report["findings"]
    assert "evidence: the pod was restarted" in report["findings"]
    assert "action: raise the memory limit" in report["findings"]
    assert chr(34) + "signature" + chr(34) not in report["findings"]


def test_the_actions_are_read_as_actions(tmp_path):
    """An action carries its kind, its risk and its command."""
    actions = (
        "[{ id: \"a1\", kind: \"increase_memory_limit\", risk: \"low\","
        " description: \"raise the memory limit of the workload\","
        " command: \"kubectl set resources deployment hello-world\" }]"
    )
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, "[]", actions)
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          actions: globalThis.elements["remediation-output"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "increase_memory_limit" in report["actions"]
    assert "raise the memory limit of the workload" in report["actions"]
    assert "kubectl set resources" in report["actions"]
    assert chr(34) + "kind" + chr(34) not in report["actions"]


def test_the_findings_tab_appears_after_the_observation(tmp_path):
    """The tab of the observation opens when the operator asks for it."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, "[]", "[]")
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        const afterDeployment = {
          hidden: globalThis.elements["work-tab-findings"].hidden,
        };
        await globalThis.elements["observe-button"].listeners.click[0]();
        console.log(JSON.stringify({
          afterDeployment: afterDeployment,
          afterObservation: {
            hidden: globalThis.elements["work-tab-findings"].hidden,
            selected: globalThis.elements["work-tab-findings"].className,
          },
        }));
        """
    )

    report = json.loads(output)
    assert report["afterDeployment"]["hidden"] is True
    assert report["afterObservation"]["hidden"] is False
    assert report["afterObservation"]["selected"] == "tab selected"


def test_a_new_deployment_closes_the_observation_again(tmp_path):
    """The observation belongs to the deployment it read."""
    output = _run(
        tmp_path,
        """
        portal.state.planId = "plan1";
        globalThis.elements["approver"].value = "cavin";
        """
        + _answers(DEPLOYED, "[]", "[]")
        + """
        await globalThis.elements["execute-button"].listeners.click[0]();
        await globalThis.elements["observe-button"].listeners.click[0]();
        await globalThis.elements["execute-button"].listeners.click[0]();
        console.log(JSON.stringify({
          hidden: globalThis.elements["work-tab-findings"].hidden,
          findings: globalThis.elements["findings-output"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert report["hidden"] is True
    assert "not observed yet" in report["findings"]
