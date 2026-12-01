"""Tests that the Mermaid diagram files stay renderable."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from validate_diagrams import (  # noqa: E402
    DIAGRAM_DIR,
    check_embedded_blocks,
    check_file,
    check_references,
)


def test_diagram_directory_is_populated():
    files = sorted(DIAGRAM_DIR.glob("*.mmd"))
    assert len(files) >= 10
    assert {path.name for path in files} >= {
        "system-context.mmd",
        "container-architecture.mmd",
        "deployment-sequence.mmd",
        "job-state-machine.mmd",
        "security-trust-boundaries.mmd",
    }


def test_every_diagram_holds_pure_mermaid():
    problems: list[str] = []
    for path in sorted(DIAGRAM_DIR.glob("*.mmd")):
        problems.extend(check_file(path))
    assert problems == []


def test_documentation_links_resolve():
    assert check_references() == []


def test_embedded_diagrams_match_their_sources():
    assert check_embedded_blocks() == []
