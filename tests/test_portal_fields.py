"""Tests for the hints and the rows of the portal.

A reader learns a field by hovering it, so every field of the page
carries a hint that says what the field is and what the agent does with
it. A row the operator added by mistake can be taken away again, because
a row that stays in the form is a row that travels with the plan.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "deploy_agent"
    / "portal"
    / "index.html"
)

FIELD = re.compile(r"<(input|select|textarea|button)([^>]*)>", re.DOTALL)


def test_every_field_of_the_page_carries_a_hint():
    """The reader hovers a field and learns what it is."""
    text = PAGE.read_text(encoding="utf-8")
    fields = FIELD.findall(text)
    assert fields, "the page carries no field"

    without = []
    for tag, attributes in fields:
        if 'title="' not in attributes:
            name = re.search(r'(?:name|id)="([^"]+)"', attributes)
            without.append(name.group(1) if name else tag)
    assert without == [], "fields without a hint: " + ", ".join(without)


def test_the_hint_of_a_field_says_what_it_is():
    """A hint is a sentence, and it is not empty."""
    text = PAGE.read_text(encoding="utf-8")
    titles = re.findall(r'title="([^"]*)"', text)
    assert titles
    for title in titles:
        assert len(title) > 20, title
        assert title.endswith("."), title


def test_the_values_of_the_vault_follow_the_path(tmp_path):
    """The group of the vault belongs to the cloud path alone."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        const form = globalThis.elements["plan-form"];
        const groups = form.querySelectorAll("[data-paths]");
        const vault = groups[2];
        const onCloud = vault.hidden;
        form.elements.target.value = "local";
        await form.listeners.change[0]({ target: { name: "target" } });
        const onLocal = vault.hidden;
        form.elements.target.value = "vm";
        await form.listeners.change[0]({ target: { name: "target" } });
        const onMachine = vault.hidden;
        form.elements.target.value = "cloud";
        await form.listeners.change[0]({ target: { name: "target" } });
        const back = vault.hidden;
        console.log(JSON.stringify({
          onCloud: onCloud,
          onLocal: onLocal,
          onMachine: onMachine,
          back: back,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["onCloud"] is False
    assert report["onLocal"] is True
    assert report["onMachine"] is True
    assert report["back"] is False


def test_a_row_of_the_vault_can_be_taken_away(tmp_path):
    """A reference the operator added by mistake does not travel with the plan."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        await globalThis.elements["key-vault-add-button"].listeners.click[0]();
        const field = globalThis.elements["key-vault-references"];
        const row = field.children[0];
        const hint = row.querySelector(".vault-name").getAttribute("title");
        const remove = row.querySelector(".vault-remove");
        const before = field.children.length;
        await remove.listeners.click[0]();
        console.log(JSON.stringify({
          hint: hint,
          before: before,
          after: field.children.length,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["before"] == 1
    assert report["after"] == 0
    assert "STRIPE_SECRET_KEY" in report["hint"]


def test_a_value_the_operator_added_can_be_taken_away(tmp_path):
    """A value the detector could not see can be removed from the form."""
    from portal_harness import run_portal

    try:
        output = run_portal(
            tmp_path,
            """
        await globalThis.elements["secret-add-button"].listeners.click[0]();
        const field = globalThis.elements["secret-fields"];
        const row = field.children[0];
        const remove = row.querySelector(".field-remove");
        const hint = row.querySelector(".field-value").getAttribute("title");
        const before = field.children.length;
        await remove.listeners.click[0]();
        console.log(JSON.stringify({
          hint: hint,
          before: before,
          after: field.children.length,
        }));
        """,
        )
    except RuntimeError:
        pytest.skip("node is not installed")

    report = json.loads(output)
    assert report["before"] == 1
    assert report["after"] == 0
    assert "secret" in report["hint"].lower()
