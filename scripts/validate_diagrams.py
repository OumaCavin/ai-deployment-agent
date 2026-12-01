"""Validate the Mermaid diagram files.

A .mmd file holds pure Mermaid source so that GitHub renders it directly. The
checks here enforce that contract: a supported diagram type on the first line,
no code fences, no markdown headers, balanced subgraph blocks and no prose
outside the diagram.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIAGRAM_DIR = ROOT / "docs" / "diagrams"

SUPPORTED_TYPES = (
    "flowchart ",
    "graph ",
    "sequenceDiagram",
    "stateDiagram-v2",
    "stateDiagram",
    "classDiagram",
    "erDiagram",
    "journey",
    "gantt",
    "pie ",
    "mindmap",
    "timeline",
    "gitGraph",
)

SUBGRAPH_PATTERN = re.compile(r"^\s*subgraph\b")
END_PATTERN = re.compile(r"^\s*end\s*$")
SEQUENCE_BLOCK_PATTERN = re.compile(
    r"^\s*(loop|alt|opt|par|critical|rect|break)\b", re.IGNORECASE
)
FENCE = chr(96) * 3


def check_file(path: Path) -> list[str]:
    """Return the problems found in one diagram file."""
    problems: list[str] = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    if not lines:
        return [f"{path.name}: file is empty"]

    first = next((line.strip() for line in lines if line.strip()), "")
    if not first.startswith(SUPPORTED_TYPES):
        problems.append(f"{path.name}: first line is not a supported Mermaid diagram type")

    for number, line in enumerate(lines, start=1):
        if FENCE in line:
            problems.append(f"{path.name}:{number}: contains a code fence, the file must hold raw Mermaid")
        if line.lstrip().startswith("#"):
            problems.append(f"{path.name}:{number}: contains a markdown header")

    if first.startswith(("flowchart", "graph")):
        depth = 0
        for number, line in enumerate(lines, start=1):
            if SUBGRAPH_PATTERN.match(line):
                depth += 1
            elif END_PATTERN.match(line):
                depth -= 1
                if depth < 0:
                    problems.append(f"{path.name}:{number}: unmatched end keyword")
                    break
        if depth != 0:
            problems.append(f"{path.name}: {depth} subgraph block(s) are not closed")
    elif first.startswith("sequenceDiagram"):
        depth = 0
        for number, line in enumerate(lines, start=1):
            if SEQUENCE_BLOCK_PATTERN.match(line):
                depth += 1
            elif END_PATTERN.match(line):
                depth -= 1
                if depth < 0:
                    problems.append(f"{path.name}:{number}: unmatched end keyword")
                    break
        if depth != 0:
            problems.append(f"{path.name}: {depth} sequence block(s) are not closed")

    return problems


def check_references() -> list[str]:
    """Check that every diagram link in the documentation resolves."""
    problems: list[str] = []
    link_pattern = re.compile(r"\]\((docs/diagrams/[^)]+\.mmd)\)")
    for document in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        if not document.is_file():
            continue
        for target in link_pattern.findall(document.read_text(encoding="utf-8")):
            if not (ROOT / target).is_file():
                problems.append(f"{document.name}: link to missing diagram {target}")
    return problems


def check_embedded_blocks() -> list[str]:
    """Check that every embedded Mermaid block matches a diagram source file."""
    problems: list[str] = []
    sources = {
        path.read_text(encoding="utf-8").strip(): path.name
        for path in DIAGRAM_DIR.glob("*.mmd")
    }
    pattern = re.compile(re.escape(FENCE) + r"mermaid\n([\s\S]*?)\n" + re.escape(FENCE))
    for document in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        if not document.is_file():
            continue
        for block in pattern.findall(document.read_text(encoding="utf-8")):
            if block.strip() not in sources:
                problems.append(
                    f"{document.name}: embedded diagram does not match any file in {DIAGRAM_DIR.name}"
                )
    return problems


def main(argv: list[str] | None = None) -> int:
    """Validate every diagram file and return a process exit code."""
    del argv
    if not DIAGRAM_DIR.is_dir():
        print("FAIL no diagram directory found")
        return 1

    problems: list[str] = []
    files = sorted(DIAGRAM_DIR.glob("*.mmd"))
    if not files:
        problems.append("no diagram files found")
    for path in files:
        problems.extend(check_file(path))
    problems.extend(check_references())
    problems.extend(check_embedded_blocks())

    if problems:
        for problem in problems:
            print(f"FAIL {problem}")
        return 1

    print(f"OK {len(files)} Mermaid diagrams validated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
