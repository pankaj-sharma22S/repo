"""Repository architecture graphs and PNG rendering."""
from __future__ import annotations

import os
import posixpath
import re
from math import ceil
from pathlib import Path, PurePosixPath
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .settings import GENERATED_GRAPH_PATH

def _component_group(path: str) -> str:
    dirs = list(PurePosixPath(path).parts[:-1])
    if dirs and dirs[0].lower() in {"src", "lib", "app", "pkg"} and len(dirs) > 1:
        return "/".join(dirs[:2])
    return dirs[0] if dirs else "application"

def _label(value: str) -> str:
    words = re.sub(r"[_-]+", " ", value.split("/")[-1]).split()
    acronyms = {"api": "API", "db": "Database", "ui": "UI", "mcp": "MCP", "auth": "Auth"}
    return " ".join(acronyms.get(word.lower(), word.capitalize()) for word in words)

def build_architecture_graph(repository: str, evidence: dict[str, Any], source_text: dict[str, str]) -> dict[str, Any]:
    reviewed = evidence.get("documentation_and_source_files", [])
    source_paths = [item["path"] for item in reviewed if item.get("kind") == "application_source"]
    groups: dict[str, list[str]] = {}
    for path in source_paths:
        groups.setdefault(_component_group(path), []).append(path)
    root_id = "project-root"
    nodes = [{"data": {"id": root_id, "label": _label(repository.split("/")[-1]), "type": "project", "description": f"Architecture map for {repository}. Test and generated files are excluded."}}]
    edges, group_ids = [], {}
    for group, paths in sorted(groups.items()):
        slug = re.sub(r"[^a-z0-9]+", "-", group.lower()).strip("-") or "application"
        node_id = "component-" + slug
        group_ids[group] = node_id
        examples = ", ".join(PurePosixPath(path).name for path in paths[:5])
        nodes.append({"data": {"id": node_id, "label": _label(group), "type": "component", "description": f"{len(paths)} source modules grouped here. Examples: {examples}."}})
        edges.append({"data": {"id": "contains-" + slug, "source": root_id, "target": node_id, "label": "contains"}})

    module_paths = {PurePosixPath(path).with_suffix("").as_posix(): path for path in source_paths}
    file_groups = {path: _component_group(path) for path in source_paths}
    deps: set[tuple[str, str]] = set()
    py_import = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.MULTILINE)
    js_import = re.compile(r"(?:from\s+|require\()\s*['\"]([^'\"]+)['\"]")
    for path, content in source_text.items():
        refs = [(a or b).replace(".", "/") for a, b in py_import.findall(content)]
        refs += [posixpath.normpath(posixpath.join(posixpath.dirname(path), ref)) for ref in js_import.findall(content) if ref.startswith(".")]
        for ref in refs:
            target = next((candidate for module, candidate in module_paths.items() if module.endswith(ref) or ref.endswith(module)), None)
            if target is None:
                target = next((candidate for candidate in source_paths if candidate.startswith(ref.rstrip("/") + "/")), None)
            left, right = file_groups.get(path), file_groups.get(target or "")
            if left and right and left != right:
                deps.add((left, right))
    for left, right in sorted(deps):
        edges.append({"data": {"id": f"dependency-{group_ids[left]}-{group_ids[right]}", "source": group_ids[left], "target": group_ids[right], "label": "imports"}})

    manifest_text = " ".join(
        item.get("content_with_line_numbers", "")
        for item in reviewed
        if item.get("path", "").lower() != "readme.md"
    )
    import_lines = "\n".join(
        line for text in source_text.values() for line in text.splitlines()
        if re.match(r"^\s*(?:from\s+|import\s+|(?:export\s+)?(?:const|let)\s+.+\s*=\s*(?:require|import)\()", line)
    )
    observed = (manifest_text + "\n" + import_lines).lower()
    all_paths = source_paths + [item["path"] for item in reviewed]
    rules = [
        ("Python", (".py", "requirements.txt", "pyproject.toml")), ("JavaScript", (".js", ".jsx", "package.json")),
        ("TypeScript", (".ts", ".tsx")), ("Go", (".go", "go.mod")), ("Rust", (".rs", "cargo.toml")),
        ("FastAPI", ("fastapi",)), ("Django", ("django",)), ("Flask", ("flask",)), ("React", ("react",)),
        ("Next.js", ("next",)), ("Vue", ("vue",)), ("Express", ("express",)), ("LangGraph", ("langgraph",)),
        ("LangChain", ("langchain",)), ("PostgreSQL", ("postgresql", "psycopg", "asyncpg")),
        ("SQLite", ("sqlite",)), ("MongoDB", ("mongodb", "pymongo", "mongoose")), ("Redis", ("redis",)),
    ]
    for label, markers in rules:
        if not any((marker.startswith(".") and any(path.lower().endswith(marker) for path in all_paths)) or (not marker.startswith(".") and marker in observed) for marker in markers):
            continue
        tech_id = "technology-" + re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        nodes.append({"data": {"id": tech_id, "label": label, "type": "technology", "description": "Detected in selected repository docs, manifests, or source."}})
        edges.append({"data": {"id": "uses-" + tech_id, "source": root_id, "target": tech_id, "label": "uses"}})
    return {"nodes": nodes, "edges": edges, "title": "Project architecture and module workflow"}

def _graph_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_name = "segoeuib.ttf" if bold else "segoeui.ttf"
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / font_name
    try:
        return ImageFont.truetype(str(font_path), size)
    except OSError:
        return ImageFont.load_default()

def save_graph_png(graph: dict[str, Any], destination: Path | None = None) -> Path:
    """Render the actual architecture nodes and directed connections to a PNG."""
    if destination is None:
        destination = GENERATED_GRAPH_PATH
    nodes = [
        item.get("data", item)
        for item in graph.get("nodes", [])
        if isinstance(item, dict) and isinstance(item.get("data", item), dict)
    ]
    if not nodes:
        raise ValueError("Cannot render an architecture graph without nodes.")
    node_ids = {str(node.get("id")) for node in nodes}
    edges = [
        item.get("data", item)
        for item in graph.get("edges", [])
        if isinstance(item, dict)
        and isinstance(item.get("data", item), dict)
        and str(item.get("data", item).get("source")) in node_ids
        and str(item.get("data", item).get("target")) in node_ids
    ]

    columns = 5
    row_height = 190
    node_width, node_height = 260, 118
    margin = 70
    width = margin * 2 + columns * node_width + (columns - 1) * 48
    layered = all(isinstance(node.get("layer"), int) for node in nodes)
    if layered:
        rows: dict[int, list[dict[str, Any]]] = {}
        for node in nodes:
            rows.setdefault(node["layer"], []).append(node)
        height = 230 + row_height * (max(rows) + 1) + 100
    else:
        project_nodes = [node for node in nodes if node.get("type") == "project"]
        component_nodes = [node for node in nodes if node.get("type") == "component"]
        technology_nodes = [node for node in nodes if node.get("type") == "technology"]
        other_nodes = [
            node for node in nodes
            if node not in project_nodes and node not in component_nodes and node not in technology_nodes
        ]
        rows = {}
        layer_index = 1
        for group in (component_nodes, technology_nodes, other_nodes):
            if group:
                row_count = ceil(len(group) / columns)
                for row_index in range(row_count):
                    rows[layer_index + row_index] = group[row_index * columns:(row_index + 1) * columns]
                layer_index += row_count
        for node in project_nodes:
            rows.setdefault(0, []).append(node)
        height = 230 + row_height * max(1, layer_index) + 100
    image = Image.new("RGB", (width, height), "#0b1118")
    draw = ImageDraw.Draw(image)
    title_font = _graph_font(30, bold=True)
    label_font = _graph_font(20, bold=True)
    detail_font = _graph_font(14)
    edge_font = _graph_font(13)
    draw.text((margin, 34), str(graph.get("title") or "Repository node connections"), fill="#e9f0f7", font=title_font)
    draw.text((margin, 82), f"{len(nodes)} nodes  |  {len(edges)} connections", fill="#91a2b4", font=detail_font)

    positions: dict[str, tuple[float, float]] = {}
    y_start = 310
    category_colors = {
        "project": ("#47c9a2", "#9df3d7", "#071712"),
        "component": ("#325c7a", "#77b9e6", "#f1f5fa"),
        "technology": ("#574983", "#b8a6ff", "#f1f5fa"),
        "workflow_start": ("#47c9a2", "#9df3d7", "#071712"),
        "workflow_end": ("#ef8d8d", "#ffb0b0", "#261010"),
        "agent": ("#325c7a", "#77b9e6", "#f1f5fa"),
        "mcp": ("#574983", "#b8a6ff", "#f1f5fa"),
        "llm": ("#345d4e", "#68d6aa", "#f1f5fa"),
        "process": ("#49515e", "#aab8c6", "#f1f5fa"),
    }
    for layer, group in rows.items():
        if not layered and layer == 0:
            for node in group:
                positions[str(node.get("id"))] = (width / 2, 165)
            continue
        for index, node in enumerate(group):
            row, col = divmod(index, columns)
            group_count = min(columns, len(group) - row * columns)
            x = width / 2 + (col - (group_count - 1) / 2) * (node_width + 48)
            positions[str(node.get("id"))] = (x, y_start + layer * row_height if layered else y_start + row * row_height)

    for edge_index, edge in enumerate(edges):
        source = positions.get(str(edge.get("source")))
        target = positions.get(str(edge.get("target")))
        if source is None or target is None:
            continue
        sx, sy = source
        tx, ty = target
        dx, dy = tx - sx, ty - sy
        distance = max((dx * dx + dy * dy) ** 0.5, 1)
        ux, uy = dx / distance, dy / distance
        half_w, half_h = node_width / 2, node_height / 2
        color = "#77b9e6" if edge.get("label") in {"imports", "parallel", "Send"} else "#6d8498"
        if edge.get("route") == "right":
            route_x = width - margin / 2 - (edge_index % 3) * 12
            start = (sx, sy + half_h)
            route_y = sy + half_h + 12 + (edge_index % 3) * 18
            end = (tx + half_w, ty) if tx < route_x else (tx - half_w, ty)
            draw.line((start, (sx, route_y), (route_x, route_y), (route_x, ty), end), fill=color, width=3, joint="curve")
            ux, uy = (-1, 0) if end[0] < route_x else (1, 0)
        else:
            source_scale = min(half_w / max(abs(ux), 0.001), half_h / max(abs(uy), 0.001))
            target_scale = min(half_w / max(abs(ux), 0.001), half_h / max(abs(uy), 0.001))
            start = (sx + ux * source_scale, sy + uy * source_scale)
            end = (tx - ux * target_scale, ty - uy * target_scale)
            draw.line((start, end), fill=color, width=3)
        arrow_length, arrow_width = 13, 8
        base_x, base_y = end[0] - ux * arrow_length, end[1] - uy * arrow_length
        left = (base_x - uy * arrow_width, base_y + ux * arrow_width)
        right = (base_x + uy * arrow_width, base_y - ux * arrow_width)
        draw.polygon((end, left, right), fill=color)
        label = str(edge.get("label", ""))
        if label:
            if edge.get("route") == "right":
                mid_x, mid_y = route_x, (route_y + end[1]) / 2
            else:
                mid_x, mid_y = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
            bounds = draw.textbbox((0, 0), label, font=edge_font)
            label_width = bounds[2] - bounds[0]
            draw.rounded_rectangle((mid_x - label_width / 2 - 5, mid_y - 11, mid_x + label_width / 2 + 5, mid_y + 11), radius=4, fill="#0b1118")
            draw.text((mid_x - label_width / 2, mid_y - 9), label, fill="#bdc9d5", font=edge_font)

    for node in nodes:
        node_id = str(node.get("id"))
        center = positions.get(node_id)
        if center is None:
            continue
        cx, cy = center
        node_type = str(node.get("type") or "component")
        fill, outline, text_color = category_colors.get(node_type, category_colors["component"])
        box = (cx - node_width / 2, cy - node_height / 2, cx + node_width / 2, cy + node_height / 2)
        draw.rounded_rectangle(box, radius=16, fill=fill, outline=outline, width=3)
        label = str(node.get("label") or node_id)
        max_chars = 22
        label_lines = [label[i:i + max_chars] for i in range(0, len(label), max_chars)] or [label]
        label_lines = label_lines[:2]
        line_height = 25
        label_start = cy - len(label_lines) * line_height / 2 - (7 if node.get("description") else 0)
        for line_index, line in enumerate(label_lines):
            bounds = draw.textbbox((0, 0), line, font=label_font)
            draw.text((cx - (bounds[2] - bounds[0]) / 2, label_start + line_index * line_height), line, fill=text_color, font=label_font)
        description = str(node.get("description") or "")
        if description:
            description = description if len(description) <= 40 else description[:37] + "..."
            bounds = draw.textbbox((0, 0), description, font=detail_font)
            draw.text((cx - (bounds[2] - bounds[0]) / 2, cy + 29), description, fill="#c4d0dc", font=detail_font)

    temporary_path = destination.with_name(f"{destination.stem}.{os.getpid()}.tmp")
    try:
        image.save(temporary_path, format="PNG", optimize=True)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)
    return destination

def build_agentic_workflow_graph() -> dict[str, Any]:
    """Describe the implemented LangGraph and the concrete work inside its specialist node."""
    nodes = [
        {"data": {"id": "workflow-start", "label": "START", "type": "workflow_start", "layer": 0}},
        {"data": {"id": "orchestrator", "label": "Orchestrator", "type": "agent", "layer": 1, "description": "Routes the user request"}},
        {"data": {"id": "specialist", "label": "Repository Profiler", "type": "agent", "layer": 2, "description": "LangGraph specialist node"}},
        {"data": {"id": "github-metadata", "label": "Repository Metadata", "type": "mcp", "layer": 3, "description": "GitHub MCP tool"}},
        {"data": {"id": "github-tree", "label": "Default-Branch Tree", "type": "mcp", "layer": 3, "description": "GitHub MCP tool"}},
        {"data": {"id": "github-commits", "label": "Recent Commits", "type": "mcp", "layer": 3, "description": "GitHub MCP tool"}},
        {"data": {"id": "github-actions", "label": "Actions Runs", "type": "mcp", "layer": 3, "description": "GitHub MCP tool"}},
        {"data": {"id": "github-security", "label": "Code Scanning Alerts", "type": "mcp", "layer": 3, "description": "Existing GitHub findings"}},
        {"data": {"id": "select-files", "label": "Select Evidence Files", "type": "process", "layer": 4, "description": "README, manifests, source"}},
        {"data": {"id": "read-files", "label": "Read File Contents", "type": "mcp", "layer": 5, "description": "GitHub Contents API"}},
        {"data": {"id": "summarize-files", "label": "File Summarizers", "type": "llm", "layer": 6, "description": "Parallel LLM calls, max 2"}},
        {"data": {"id": "security-summary", "label": "Security Summary", "type": "llm", "layer": 6, "description": "Summarizes actual alerts"}},
        {"data": {"id": "synthesize-report", "label": "Evidence Synthesis", "type": "llm", "layer": 7, "description": "Grounded report for user"}},
        {"data": {"id": "graph-maker", "label": "Architecture Graph", "type": "process", "layer": 8, "description": "Components and imports"}},
        {"data": {"id": "finalize", "label": "Finalize Response", "type": "process", "layer": 9, "description": "Text plus map"}},
        {"data": {"id": "workflow-end", "label": "END", "type": "workflow_end", "layer": 10}},
    ]
    edges = [
        ("workflow-start", "orchestrator", "request"),
        ("orchestrator", "specialist", "Send"),
        ("specialist", "github-metadata", "parallel"),
        ("specialist", "github-tree", "parallel"),
        ("specialist", "github-commits", "parallel"),
        ("specialist", "github-actions", "parallel"),
        ("specialist", "github-security", "parallel"),
        ("github-tree", "select-files", "paths"),
        ("select-files", "read-files", "selected paths"),
        ("read-files", "summarize-files", "file evidence"),
        ("summarize-files", "synthesize-report", "summaries"),
        ("github-metadata", "synthesize-report", "metadata"),
        ("github-commits", "synthesize-report", "history"),
        ("github-actions", "synthesize-report", "CI status"),
        ("github-security", "security-summary", "open alerts"),
        ("security-summary", "synthesize-report", "LLM summary"),
        ("synthesize-report", "graph-maker", "source evidence"),
        ("graph-maker", "finalize", "graph data"),
        ("finalize", "workflow-end", "response"),
    ]
    return {
        "title": "GitScope Agentic Analysis Workflow",
        "nodes": nodes,
        "edges": [
            {
                "data": {
                    "id": f"workflow-edge-{index}",
                    "source": source,
                    "target": target,
                    "label": label,
                    **({"route": "right"} if source in {"github-metadata", "github-commits", "github-actions"} else {}),
                }
            }
                for index, (source, target, label) in enumerate(edges, start=1)
        ],
    }
