"""Tests for the template of the values in the portal.

The operator can read the values from a file, and the file has to be
written first. The template names the values the application reads and
holds no value, so it can be downloaded and handed to whoever fills it in.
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


def test_the_template_is_offered_for_download(tmp_path):
    """The button writes the file the operator fills in."""
    output = _run(
        tmp_path,
        r"""
        portal.state.planId = "plan1";
        globalThis.responses["/api/plans/plan1/secret/template"] = {
          body: {
            filename: "tour-values.env",
            keys: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
            content: "# the values\nSUPABASE_URL=\nSTRIPE_SECRET_KEY=\n",
          },
        };
        await globalThis.elements["secret-template-button"].listeners.click[0]();
        const link = globalThis.elements["secret-template-link"];
        console.log(JSON.stringify({
          href: link.href,
          download: link.download,
          hidden: link.hidden,
          note: globalThis.elements["secret-note"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert report["download"] == "tour-values.env"
    assert "SUPABASE_URL" in report["href"]
    assert report["hidden"] is False
    assert "no value at all" in report["note"]


def test_the_template_needs_a_plan(tmp_path):
    """Without a plan the agent does not know which values to name."""
    output = _run(
        tmp_path,
        r"""
        portal.state.planId = "";
        await globalThis.elements["secret-template-button"].listeners.click[0]();
        console.log(JSON.stringify({
          note: globalThis.elements["secret-note"].textContent,
        }));
        """
    )

    report = json.loads(output)
    assert "generate the plan first" in report["note"]
