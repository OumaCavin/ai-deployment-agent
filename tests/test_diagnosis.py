"""Tests for failure classification and remediation proposals."""

from __future__ import annotations

from deploy_agent.diagnosis import build_actions, classify, extract_error_lines


def test_classifies_out_of_memory():
    findings = classify(
        [{"name": "api-1", "phase": "Running", "restarts": 4, "last_exit_code": 137, "last_reason": "OOMKilled"}],
        [],
        [],
    )
    assert findings[0].signature == "out_of_memory"
    assert "increase_memory_limit" in findings[0].proposed_actions


def test_classifies_image_pull_failure():
    findings = classify([], ['Failed: Failed to pull image "helloworld:1"'], [])
    assert findings[0].signature == "image_pull_failure"


def test_classifies_crash_loop():
    findings = classify(
        [{"name": "api-1", "phase": "Running", "restarts": 9, "last_exit_code": 1, "last_reason": "Error"}],
        ["Back-off restarting failed container"],
        [],
    )
    assert findings[0].signature == "container_crash"


def test_actions_stay_inside_the_allowlist():
    findings = classify(
        [{"name": "api-1", "phase": "Running", "restarts": 3, "last_exit_code": 1, "last_reason": "Error"}],
        ["Back-off restarting failed container"],
        [],
    )
    actions = build_actions(findings[0], "apps", "hello-world", "hello-world")
    assert actions
    assert all(action.kind in {"rollout_undo", "restart_rollout"} for action in actions)


def test_extract_error_lines():
    lines = extract_error_lines(["INFO started", "ERROR connection refused", "ERROR timeout"])
    assert lines == ["ERROR connection refused", "ERROR timeout"]
