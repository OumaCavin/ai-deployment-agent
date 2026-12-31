"""Helpers that the tests of the agent share.

A deployment runs in the background, so a test that reads the result of
one waits for the result instead of assuming it.
"""

from __future__ import annotations

import time

# The states of a deployment that is still under way.
RUNNING_STATES = ("running", "pipeline_created")


def wait_for_job(client, job_id: str, timeout: float = 30.0) -> dict:
    """Wait until the deployment of the job is over, and return it."""
    deadline = time.monotonic() + timeout
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job.get("status") not in RUNNING_STATES:
            return job
        if time.monotonic() > deadline:
            raise AssertionError("the deployment did not finish")
        time.sleep(0.02)
