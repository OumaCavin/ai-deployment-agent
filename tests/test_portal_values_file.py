"""Tests for the values the operator reads from a file.

The file is read in the browser and it fills the fields of the panel, so
the operator sees the values before the secret is created. Nothing is
sent until the secret is created, and a recommendation opens the panel
without taking away what the operator has already written.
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


# The panel of the values, with the two values the application reads.
PANEL = """
portal.state.planId = "plan1";
globalThis.responses["/api/plans/plan1/secret"] = {
  body: {
    secret: "tour-values",
    namespace: "apps-tour",
    required: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
    present: [],
    absent: ["SUPABASE_URL", "STRIPE_SECRET_KEY"],
    reachable: true,
  },
};
await portal.loadSecret();
"""

# What the panel holds after the file was read.
REPORT = """
const fields = globalThis.elements["secret-fields"];
console.log(JSON.stringify({
  rows: fields.children.map(function (row) {
    return {
      key: row.children[0].value,
      value: row.children[1].value,
    };
  }),
  note: globalThis.elements["secret-note"].textContent,
}));
"""


def _read_file(tmp_path, content, extra=""):
    """Read a file of values in the panel and return what the panel holds."""
    body = (
        PANEL
        + 'globalThis.elements["secret-file"].files = [\n'
        + "  { text: async function () { return "
        + json.dumps(content)
        + "; } },\n"
        + "];\n"
        + 'await globalThis.elements["secret-file"].listeners.change[0]();\n'
        + extra
        + REPORT
    )
    return json.loads(_run(tmp_path, body))


def test_the_file_fills_the_fields_of_the_panel(tmp_path):
    """The operator sees the values of the file before the secret is made."""
    report = _read_file(
        tmp_path,
        "SUPABASE_URL=https://example.test\nSTRIPE_SECRET_KEY=sk_live_1\n",
    )

    rows = report["rows"]
    assert rows[0]["key"] == "SUPABASE_URL"
    assert rows[0]["value"] == "https://example.test"
    assert rows[1]["key"] == "STRIPE_SECRET_KEY"
    assert rows[1]["value"] == "sk_live_1"
    assert "filled 2" in report["note"]


def test_the_name_of_a_value_is_never_overwritten_by_the_file(tmp_path):
    """The file fills the value of a field, not the name of it."""
    report = _read_file(
        tmp_path,
        "SUPABASE_URL=https://example.test\nSTRIPE_SECRET_KEY=sk_live_1\n",
    )

    keys = [row["key"] for row in report["rows"]]
    assert keys == ["SUPABASE_URL", "STRIPE_SECRET_KEY"]


def test_the_file_reports_the_value_it_does_not_carry(tmp_path):
    """The operator reads what the file did not bring."""
    report = _read_file(tmp_path, "SUPABASE_URL=https://example.test\n")

    rows = report["rows"]
    assert rows[0]["value"] == "https://example.test"
    assert rows[1]["value"] == ""
    assert "did not carry" in report["note"]
    assert "STRIPE_SECRET_KEY" in report["note"]


def test_a_name_the_panel_does_not_carry_becomes_a_field_of_its_own(tmp_path):
    """The application reads a value the detector could not see."""
    report = _read_file(
        tmp_path,
        "SUPABASE_URL=https://example.test\nEXTRA_TOKEN=abc123\n",
    )

    rows = report["rows"]
    assert rows[2]["key"] == "EXTRA_TOKEN"
    assert rows[2]["value"] == "abc123"
    assert "added 1" in report["note"]


def test_a_recommendation_does_not_take_away_the_values(tmp_path):
    """The recommendation opens the panel, it does not clear it."""
    output = _run(
        tmp_path,
        PANEL
        + """
        const fields = globalThis.elements["secret-fields"];
        fields.children[0].children[1].value = "https://example.test";
        await portal.runSuggestion({
          id: "create_secret",
          title: "create the secret tour-values",
          kind: "secret",
          confidence: "high",
          keys: ["SUPABASE_URL"],
        });
        const rows = globalThis.elements["secret-fields"].children;
        console.log(JSON.stringify({
          rows: rows.map(function (row) {
            return {
              key: row.children[0].value,
              value: row.children[1].value,
            };
          }),
          note: globalThis.elements["suggestion-note"].textContent,
        }));
        """,
    )

    report = json.loads(output)
    rows = report["rows"]
    assert rows[0]["key"] == "SUPABASE_URL"
    assert rows[0]["value"] == "https://example.test"
    assert "supply the values" in report["note"]


def test_the_values_are_cleared_once_the_secret_is_created(tmp_path):
    """The values are used once, and the panel does not keep them."""
    output = _run(
        tmp_path,
        PANEL
        + """
        globalThis.responses["/api/plans/plan1/secret"] = {
          body: {
            plan_id: "plan1",
            secret: "tour-values",
            namespace: "apps-tour",
            required: ["SUPABASE_URL"],
            present: ["SUPABASE_URL"],
            absent: [],
            reachable: true,
            keys: ["SUPABASE_URL"],
            absent: [],
            declared: [],
            restarted: false,
            output: "",
          },
        };
        globalThis.elements["secret-approver"].value = "cavin.otieno";
        const fields = globalThis.elements["secret-fields"];
        fields.children[0].children[1].value = "https://example.test";
        await globalThis.elements["secret-form"].listeners.submit[0]({
          preventDefault: function () {},
        });
        const rows = globalThis.elements["secret-fields"].children;
        console.log(JSON.stringify({
          rows: rows.map(function (row) {
            return {
              key: row.children[0].value,
              value: row.children[1].value,
            };
          }),
          calls: globalThis.calls.filter(function (call) {
            return (
              call.url === "/api/plans/plan1/secret" && call.method === "POST"
            );
          }),
        }));
        """,
    )

    report = json.loads(output)
    assert report["calls"], "the values were not sent"
    assert report["calls"][0]["body"]["values"] == {
        "SUPABASE_URL": "https://example.test"
    }
    assert report["calls"][0]["body"]["approver"] == "cavin.otieno"
    # The value is used once, so the field is empty afterwards.
    assert report["rows"][0]["value"] == ""
