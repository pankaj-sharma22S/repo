"""FastAPI application and LangGraph orchestration for GitScope."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Annotated, Any, TypedDict

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

from .graphs import (
    build_agentic_workflow_graph,
    build_architecture_graph,
    save_graph_png,
)
from .repository_analysis import (
    _read_repo_evidence,
    _select_repository_files,
    invoke_agent,
    summarize_file,
    summarize_security_findings,
)
from .settings import (
    GENERATED_ARCHITECTURE_PATH,
    GENERATED_GRAPH_PATH,
    MODEL_NAME,
    MODEL_PROVIDER,
    OLLAMA_MODEL,
    ROOT,
    make_mcp_client,
)

logger = logging.getLogger("repository_profiler")


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    repository: str = Field(min_length=3, max_length=240)


class ChatResponse(BaseModel):
    text_response: str
    graph_data: dict[str, Any]


class AnalysisState(TypedDict, total=False):
    prompt: str
    repository: str
    tasks: list[dict[str, str]]
    results: Annotated[list[dict[str, Any]], lambda a, b: a + b]
    graph_json: dict[str, Any]
    text_response: str


app = FastAPI(title="AI GitHub Analyzer", version="1.0.0")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


async def route(state: AnalysisState) -> dict[str, Any]:
    return {"tasks": [{"agent": "repo_profiler", "task": state["prompt"]}]}

async def specialist(state: AnalysisState) -> dict[str, Any]:
    repository = state["repository"]
    client = make_mcp_client()
    tools = {tool.name: tool for tool in await client.get_tools()}
    evidence, source_text = await _read_repo_evidence(tools, repository, state["prompt"])
    if evidence.get("documentation_and_source_files"):
        semaphore = asyncio.Semaphore(2)
        file_summaries, security_summary = await asyncio.gather(
            asyncio.gather(*[
                summarize_file(item, semaphore)
                for item in evidence["documentation_and_source_files"]
            ]),
            summarize_security_findings(evidence.get("security_scan", {"available": False})),
        )
        synthesis_evidence = {
            "repository": repository,
            "repository_info": evidence.get("repository_info", {}),
            "default_branch": evidence.get("default_branch"),
            "recent_commits": evidence.get("recent_commits", {}),
            "workflow_runs": evidence.get("workflow_runs", {}),
            "github_code_scanning_alerts": evidence.get("security_scan", {}),
            "llm_security_summary": security_summary,
            "major_areas": evidence.get("major_areas", []),
            "repository_file_count": evidence.get("repository_file_count", 0),
            "analysis_scope": evidence.get("analysis_scope"),
            "file_summaries": file_summaries,
            "limitations": evidence.get("limitations", []),
            "reviewed_paths": [item["path"] for item in evidence["documentation_and_source_files"]],
            "synthesis_requirements": [
                "Answer the user's question specifically, using repository metadata, file summaries, commit history, workflow runs, and code-scanning alert evidence as distinct sources.",
                "Cite repository paths from reviewed_paths only. Never claim you inspected source files not in that list.",
                "Report exact recent commit subjects and workflow status only from the API records supplied.",
                "Use llm_security_summary for a concise security section. It summarizes only open alerts fetched from GitHub Code Scanning; this application did not execute a new scan.",
                "When there are no workflow records, explicitly say CI status could not be confirmed from the accessible GitHub Actions runs.",
                "State limits arising from truncated tree, unreadable files, or unavailable optional evidence.",
            ],
        }
        summary_words = sum(len(item["summary"].split()) for item in file_summaries)
        if summary_words > 1100:
            for item in file_summaries:
                words = item["summary"].split()
                item["summary"] = " ".join(words[:65])
        answer = await invoke_agent(state["prompt"], synthesis_evidence)
        paths = [item["path"] for item in evidence["documentation_and_source_files"]]
        answer += "\n\n### Files reviewed\n" + "\n".join(f"- {path}" for path in paths)
    else:
        security_summary = await summarize_security_findings(evidence.get("security_scan", {"available": False}))
        answer = (
            "### Project overview\nNo readable README, configuration, or application source files were found. "
            "The project purpose and implementation cannot be confirmed from the available evidence.\n\n"
            "### Repository facts\n"
            f"GitHub metadata: {json.dumps(evidence.get('repository_info', {}), ensure_ascii=False)}\n\n"
            f"### GitHub Code Scanning\n{security_summary}\n\n"
            "### Limitations\nThe repository file tree contained no supported files for analysis."
        )
    return {"results": [{"agent": "repo_profiler", "task": state["prompt"], "evidence": evidence, "answer": answer, "source_text": source_text}]}

async def make_graph(state: AnalysisState) -> dict[str, Any]:
    result = state.get("results", [{}])[-1]
    return {"graph_json": build_architecture_graph(state.get("repository", ""), result.get("evidence", {}), result.get("source_text", {}))}

def render_text(results: list[dict[str, Any]]) -> str:
    return results[-1].get("answer", "No repository report was produced.").strip() if results else "No repository report was produced."

def build_graph():
    graph = StateGraph(AnalysisState)
    graph.add_node("orchestrator", route)
    graph.add_node("specialist", specialist)
    graph.add_node("graph_maker", make_graph)
    graph.add_node("finalize", lambda state: {"text_response": render_text(state.get("results", []))})
    graph.add_edge(START, "orchestrator")
    graph.add_conditional_edges("orchestrator", lambda state: [
        Send("specialist", {"prompt": state["prompt"], "repository": state["repository"], "task": task})
        for task in state["tasks"]
    ])
    graph.add_edge("specialist", "graph_maker")
    graph.add_edge("graph_maker", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


@app.get("/api/health")
async def health() -> dict[str, str]:
    model = OLLAMA_MODEL if MODEL_PROVIDER == "ollama" else MODEL_NAME
    return {"status": "ok", "provider": MODEL_PROVIDER, "model": model}

@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    repository = request.repository.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise HTTPException(status_code=422, detail="Repository must use owner/repository format.")
    try:
        result = await workflow.ainvoke({"prompt": request.prompt, "repository": repository, "results": []})
        graph_data = result.get("graph_json", {"nodes": [], "edges": []})
        save_graph_png(graph_data, GENERATED_ARCHITECTURE_PATH)
        return ChatResponse(text_response=result.get("text_response", "No repository report was produced."), graph_data=graph_data)
    except Exception as exc:
        message = str(exc)
        logger.exception("Repository analysis failed for %s", repository)
        if "GitHub" in message or "github" in message.lower():
            status_code = 503 if any(code in message for code in ("temporarily unavailable", "rate limit", "network access")) else 502
            raise HTTPException(status_code=status_code, detail=message) from exc
        if "GEMINI_API_KEY" in message or "ollama" in message.lower() or "connection refused" in message.lower():
            raise HTTPException(status_code=503, detail=message) from exc
        raise HTTPException(status_code=500, detail="Repository analysis failed. Check the server log for the underlying error.") from exc

@app.get("/api/graph.png", response_class=FileResponse)
async def get_graph_png() -> FileResponse:
    if not GENERATED_GRAPH_PATH.is_file():
        raise HTTPException(status_code=404, detail="No graph image has been generated yet. Analyze a repository first.")
    return FileResponse(GENERATED_GRAPH_PATH, media_type="image/png", filename="graph.png")

@app.get("/api/workflow-graph")
async def get_workflow_graph() -> dict[str, Any]:
    return AGENTIC_WORKFLOW_GRAPH

@app.get("/api/architecture.png", response_class=FileResponse)
async def get_architecture_png() -> FileResponse:
    if not GENERATED_ARCHITECTURE_PATH.is_file():
        raise HTTPException(status_code=404, detail="Analyze a repository before downloading its architecture image.")
    return FileResponse(GENERATED_ARCHITECTURE_PATH, media_type="image/png", filename="architecture.png")


workflow = build_graph()

AGENTIC_WORKFLOW_GRAPH = build_agentic_workflow_graph()

save_graph_png(AGENTIC_WORKFLOW_GRAPH)

app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
