import asyncio
import struct
from pathlib import Path

from fastapi.testclient import TestClient
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableLambda

from mcp_server import server
from orchestrator import llm_chains
from orchestrator import main


class FakeTool:
    def __init__(self, name, handler):
        self.name = name
        self.handler = handler

    async def ainvoke(self, kwargs):
        return self.handler(**kwargs)


def test_file_selection_prioritizes_docs_and_excludes_tests():
    files = [
        {"path": "README.md"},
        {"path": "pyproject.toml"},
        {"path": "src/main.py"},
        {"path": "tests/test_main.py"},
        {"path": "vendor/library.py"},
        {"path": "src/service.py"},
    ]

    docs, sources = main._select_repository_files(files)

    assert docs == ["README.md", "pyproject.toml"]
    assert "src/main.py" in sources
    assert "src/service.py" in sources
    assert not any(path.startswith(("tests/", "vendor/")) for path in sources)


def test_file_selection_prioritizes_source_path_asked_by_user():
    files = [{"path": f"src/module_{index}.py"} for index in range(12)]

    _, sources = main._select_repository_files(files, "Explain src/module_10.py")

    assert sources[0] == "src/module_10.py"


def test_repo_evidence_contains_live_metadata_commits_and_actions():
    files = [
        {"path": "README.md"},
        {"path": "requirements.txt"},
        {"path": "src/main.py"},
        {"path": "tests/test_main.py"},
    ]
    content_by_path = {
        "README.md": "# Sample\nDocumented project purpose.",
        "requirements.txt": "fastapi>=0.115",
        "src/main.py": "from fastapi import FastAPI\napp = FastAPI()",
    }
    tools = {
        "get_repository_info": FakeTool("get_repository_info", lambda repository: {
            "name": repository, "description": "Actual GitHub description", "stars": 12,
        }),
        "get_file_tree": FakeTool("get_file_tree", lambda repository, path: {
            "repository": repository, "default_branch": "main", "truncated": False, "files": files,
        }),
        "get_recent_commits": FakeTool("get_recent_commits", lambda repository, limit: {
            "commits": [{"sha": "abc1234", "message": "Add API", "author": "Author"}],
        }),
        "get_recent_workflow_runs": FakeTool("get_recent_workflow_runs", lambda repository, limit: {
            "available": True, "workflow_runs": [{"name": "CI", "conclusion": "success"}],
        }),
        "get_file_content": FakeTool("get_file_content", lambda repository, path: {
            "path": path, "found": True, "content": content_by_path[path],
        }),
    }

    evidence, source_text = asyncio.run(main._read_repo_evidence(tools, "octo/sample"))

    assert evidence["repository_info"]["description"] == "Actual GitHub description"
    assert evidence["recent_commits"]["commits"][0]["message"] == "Add API"
    assert evidence["workflow_runs"]["workflow_runs"][0]["conclusion"] == "success"
    assert "tests/test_main.py" not in [item["path"] for item in evidence["documentation_and_source_files"]]
    assert source_text["src/main.py"].startswith("from fastapi")


def test_architecture_map_uses_reviewed_source_evidence():
    evidence = {"documentation_and_source_files": [
        {"path": "src/api/routes.py", "kind": "application_source"},
        {"path": "src/services/users.py", "kind": "application_source"},
    ]}
    source_text = {
        "src/api/routes.py": "from src.services.users import get_user",
        "src/services/users.py": "def get_user(): return None",
    }

    graph = main.build_architecture_graph("octo/sample", evidence, source_text)

    assert graph["nodes"][0]["data"]["id"] == "project-root"
    assert any(edge["data"]["label"] == "imports" for edge in graph["edges"])


def test_graph_png_renders_node_connections(tmp_path):
    graph = {
        "title": "Sample connections",
        "nodes": [
            {"data": {"id": "project", "label": "sample", "type": "project"}},
            {"data": {"id": "api", "label": "API", "type": "component", "description": "Entry point"}},
            {"data": {"id": "service", "label": "Service", "type": "component", "description": "Business logic"}},
        ],
        "edges": [
            {"data": {"source": "project", "target": "api", "label": "contains"}},
            {"data": {"source": "api", "target": "service", "label": "imports"}},
        ],
    }
    output = tmp_path / "graph.png"

    result = main.save_graph_png(graph, output)

    assert result == output
    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", output.read_bytes()[16:24])
    assert width >= 1200
    assert height >= 500


def test_agentic_workflow_graph_matches_analysis_flow():
    graph = main.build_agentic_workflow_graph()
    node_ids = {node["data"]["id"] for node in graph["nodes"]}
    connections = {
        (edge["data"]["source"], edge["data"]["target"])
        for edge in graph["edges"]
    }

    assert graph["title"] == "GitScope Agentic Analysis Workflow"
    assert {"orchestrator", "specialist", "github-tree", "github-security", "security-summary", "summarize-files", "synthesize-report", "graph-maker", "finalize"} <= node_ids
    assert ("orchestrator", "specialist") in connections
    assert ("specialist", "github-tree") in connections
    assert ("summarize-files", "synthesize-report") in connections
    assert ("github-security", "security-summary") in connections
    assert ("security-summary", "synthesize-report") in connections
    assert ("finalize", "workflow-end") in connections


def test_agentic_workflow_png_is_generated(tmp_path):
    output = main.save_graph_png(main.build_agentic_workflow_graph(), tmp_path / "graph.png")

    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", output.read_bytes()[16:24])
    assert width >= 1200
    assert height > 1500


def test_security_alert_summary_uses_configured_llm(monkeypatch):
    received = {}

    def fake_model(prompt):
        received["messages"] = prompt.to_messages()
        return AIMessage(content="CodeQL reports one high-severity finding at `src/db.py:24`.")

    monkeypatch.setattr(llm_chains, "make_model", lambda: RunnableLambda(fake_model))
    scan = {
        "available": True,
        "findings": [{"tool": "CodeQL", "severity": "error", "path": "src/db.py", "start_line": 24}],
    }

    summary = asyncio.run(main.summarize_security_findings(scan))

    assert summary == "CodeQL reports one high-severity finding at `src/db.py:24`."
    assert isinstance(received["messages"][0], SystemMessage)
    assert isinstance(received["messages"][1], HumanMessage)
    assert "src/db.py" in received["messages"][1].content


def test_file_summarization_uses_configured_llm(monkeypatch):
    received = {}

    def fake_model(prompt):
        received["messages"] = prompt.to_messages()
        return AIMessage(content="- Role: actual API entry point.\n- Flow: receives repository input.")

    monkeypatch.setattr(llm_chains, "make_model", lambda: RunnableLambda(fake_model))
    item = {
        "path": "src/api.py",
        "kind": "application_source",
        "content_with_line_numbers": "1: def app(): pass",
    }

    summary = asyncio.run(main.summarize_file(item, asyncio.Semaphore(1)))

    assert summary["summary"].startswith("- Role: actual API entry point.")
    assert isinstance(received["messages"][0], SystemMessage)
    assert isinstance(received["messages"][1], HumanMessage)
    assert "src/api.py" in received["messages"][1].content


def test_security_alert_summary_marks_unavailable_and_empty_results():
    unavailable = asyncio.run(main.summarize_security_findings({
        "available": False,
        "reason": "Code scanning is not enabled.",
    }))
    empty = asyncio.run(main.summarize_security_findings({
        "available": True,
        "findings": [],
    }))

    assert "not enabled" in unavailable
    assert "not proof" in empty


def test_mcp_stdio_server_exposes_only_real_github_tools():
    async def get_names():
        project_root = Path(__file__).resolve().parents[1]
        client = MultiServerMCPClient({"github": {
            "transport": "stdio",
            "command": "python",
            "args": [str(project_root / "mcp_server" / "server.py")],
        }})
        return {tool.name for tool in await client.get_tools()}

    assert asyncio.run(get_names()) == {
        "get_repository_info",
        "get_file_tree",
        "get_recent_commits",
        "get_recent_workflow_runs",
        "get_code_scanning_alerts",
        "get_file_content",
    }


def test_chat_returns_workflow_analysis(monkeypatch):
    graph = {
        "nodes": [{"data": {"id": "project-root", "label": "sample", "type": "project"}}],
        "edges": [],
    }

    class FakeWorkflow:
        async def ainvoke(self, state):
            assert state["repository"] == "octo/sample"
            return {"text_response": "Analysis grounded in source.", "graph_json": graph}

    monkeypatch.setattr(main, "workflow", FakeWorkflow())
    monkeypatch.setattr(main, "GENERATED_GRAPH_PATH", Path("graph.png"))
    saved_graphs = []
    monkeypatch.setattr(main, "save_graph_png", lambda value, destination=None: saved_graphs.append((value, destination)))

    response = TestClient(main.app).post("/api/chat", json={
        "prompt": "Explain the project and its workflow.",
        "repository": "octo/sample",
    })

    assert response.status_code == 200
    assert response.json()["text_response"] == "Analysis grounded in source."
    assert saved_graphs == [(graph, main.GENERATED_ARCHITECTURE_PATH)]


def test_graph_png_endpoint_serves_generated_file(tmp_path, monkeypatch):
    image_path = tmp_path / "graph.png"
    main.save_graph_png({
        "nodes": [{"data": {"id": "project", "label": "sample", "type": "project"}}],
        "edges": [],
    }, image_path)
    monkeypatch.setattr(main, "GENERATED_GRAPH_PATH", image_path)

    response = TestClient(main.app).get("/api/graph.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_workflow_graph_endpoint_returns_langgraph_stages():
    response = TestClient(main.app).get("/api/workflow-graph")

    assert response.status_code == 200
    payload = response.json()
    assert payload["title"] == "GitScope Agentic Analysis Workflow"
    assert any(edge["data"]["source"] == "orchestrator" for edge in payload["edges"])


def test_chat_rejects_an_invalid_repository():
    response = TestClient(main.app).post("/api/chat", json={
        "prompt": "Summarize the project",
        "repository": "not-a-repository",
    })

    assert response.status_code == 422


def test_ui_links_to_agentic_workflow_png():
    response = TestClient(main.app).get("/")

    assert response.status_code == 200
    assert "View the agentic analysis workflow" in response.text
    assert 'src="/api/graph.png"' in response.text


def test_health_reports_configured_model():
    response = TestClient(main.app).get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["provider"] in {"ollama", "gemini"}
