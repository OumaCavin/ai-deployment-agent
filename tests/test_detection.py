"""Tests for stack detection."""

from __future__ import annotations

from deploy_agent.detection import detect_port, detect_stack


def test_detects_node_application(sample_app):
    files = ["package.json", "server.js"]
    contents = {
        "package.json": (sample_app / "package.json").read_text(encoding="utf-8"),
        "server.js": (sample_app / "server.js").read_text(encoding="utf-8"),
    }
    stack = detect_stack(files, contents)

    assert stack.language == "node"
    assert stack.framework == "express"
    assert stack.port == 3000
    assert stack.confidence == "high"
    assert "package.json" in stack.evidence


def test_detects_dotnet_application():
    stack = detect_stack(["src/Api/Api.csproj"], {})
    assert stack.language == "dotnet"
    assert stack.build_command.startswith("dotnet publish")


def test_detects_python_application():
    stack = detect_stack(["requirements.txt"], {"requirements.txt": "fastapi==0.110.0"})
    assert stack.language == "python"
    assert stack.framework == "fastapi"
    assert "uvicorn" in stack.start_command


def test_detects_go_application():
    stack = detect_stack(["go.mod"], {})
    assert stack.language == "go"


def test_unknown_stack_is_low_confidence():
    stack = detect_stack(["notes.txt"], {})
    assert stack.language == "unknown"
    assert stack.confidence == "low"


def test_detects_explicit_port():
    assert detect_port({"app.py": "app.run(port=9090)"}) == 9090
    assert detect_port({"main.go": "port := 8081"}) == 8081
