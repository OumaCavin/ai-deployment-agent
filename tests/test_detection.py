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
    stack = detect_stack(
        ["requirements.txt", "app.py"],
        {"requirements.txt": "fastapi==0.110.0"},
    )
    assert stack.language == "python"
    assert stack.framework == "fastapi"
    assert "uvicorn" in stack.start_command
    assert "app:app" in stack.start_command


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


def test_the_start_command_names_a_file_the_repository_carries():
    stack = detect_stack(
        ["package.json", "index.js"],
        {"package.json": "{\"name\": \"library\"}"},
    )

    assert stack.start_command == "node index.js"


def test_a_project_without_an_entry_point_has_no_start_command():
    stack = detect_stack(
        ["package.json"],
        {"package.json": "{\"name\": \"library\"}"},
    )

    assert stack.start_command == ""


def test_the_start_script_of_the_project_is_used_when_it_has_one():
    stack = detect_stack(
        ["package.json"],
        {"package.json": "{\"scripts\": {\"start\": \"node index.js\"}}"},
    )

    assert stack.start_command == "npm start"


def test_the_assembly_of_a_dotnet_project_is_named():
    stack = detect_stack(["src/Api/Api.csproj"], {})

    assert stack.start_command == "dotnet Api.dll"


def test_the_artifact_of_a_maven_project_is_named():
    stack = detect_stack(
        ["pom.xml"],
        {
            "pom.xml": (
                "<project><parent><artifactId>parent</artifactId></parent>"
                "<artifactId>checkout-service</artifactId></project>"
            )
        },
    )

    assert stack.start_command == "java -jar target/checkout-service.jar"


def test_the_jar_of_a_gradle_project_is_named():
    stack = detect_stack(
        ["build.gradle", "settings.gradle"],
        {"settings.gradle": "rootProject.name = \"checkout-service\""},
    )

    assert stack.start_command == "java -jar build/libs/checkout-service.jar"


def test_a_python_script_without_a_manifest_is_still_a_python_project():
    stack = detect_stack(["hello.py"], {})

    assert stack.language == "python"
    assert stack.start_command == "python hello.py"
    assert stack.confidence == "medium"
    assert stack.install_command == ""


def test_a_repository_without_a_runtime_is_served_as_it_is():
    stack = detect_stack(["index.html", "styles.css"], {})

    assert stack.language == "unknown"
    assert stack.confidence == "low"
    assert stack.port == 8080
