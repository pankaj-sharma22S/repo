"""Read-only GitHub repository tools exposed over MCP stdio."""
from __future__ import annotations
import base64, json, os, re, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

mcp = FastMCP("github-repository-reader")

def _github_api(repository: str, path: str) -> dict | list:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Repository must use owner/repository format.")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "GitScope-Repository-Analyzer"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request("https://api.github.com/repos/" + repository + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise ValueError("GitHub authentication failed. Check GITHUB_TOKEN.") from exc
        if exc.code == 404:
            raise ValueError(f"GitHub repository or file not found: {repository}. Check its name and access.") from exc
        if exc.code in (403, 429):
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {}
            detail = payload.get("message", "")
            remaining = exc.headers.get("X-RateLimit-Remaining", "")
            if exc.code == 429 or remaining == "0" or "rate limit" in detail.lower():
                message = "GitHub API rate limit reached. Wait for the limit to reset, or provide a token with available API quota."
            elif detail:
                message = (
                    f"GitHub denied access: {detail}. For private repositories, ensure GITHUB_TOKEN "
                    "is valid, can access this repository, and has Contents: read permission."
                )
            else:
                message = (
                    "GitHub denied access. Check GITHUB_TOKEN validity and repository access; "
                    "private repositories require Contents: read permission. The API may also be rate limited."
                )
            raise ValueError(message) from exc
        if 500 <= exc.code < 600:
            if exc.code in (502, 503, 504):
                message = (
                    f"GitHub is temporarily unavailable (HTTP {exc.code}). Retry shortly; "
                    "if this continues, check https://www.githubstatus.com."
                )
            else:
                message = f"GitHub returned a server error (HTTP {exc.code}). Retry shortly."
            raise ValueError(message) from exc
        raise ValueError(f"GitHub API request failed with status {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise ValueError("Could not connect to GitHub. Check network access and retry.") from exc

@mcp.tool()
def get_repository_info(repository: str) -> dict:
    """Return repository metadata directly from GitHub."""
    metadata = _github_api(repository, "")
    if not isinstance(metadata, dict):
        raise ValueError("GitHub returned an unexpected repository metadata response.")
    license_info = metadata.get("license")
    return {
        "name": metadata.get("full_name"),
        "description": metadata.get("description"),
        "visibility": metadata.get("visibility"),
        "default_branch": metadata.get("default_branch"),
        "language": metadata.get("language"),
        "topics": metadata.get("topics", []),
        "stars": metadata.get("stargazers_count"),
        "forks": metadata.get("forks_count"),
        "open_issues": metadata.get("open_issues_count"),
        "created_at": metadata.get("created_at"),
        "updated_at": metadata.get("updated_at"),
        "license": license_info.get("spdx_id") if isinstance(license_info, dict) else None,
        "html_url": metadata.get("html_url"),
    }

@mcp.tool()
def get_file_tree(repository: str, path: str = ".") -> dict:
    """Return actual tracked files from the selected GitHub repository."""
    metadata = _github_api(repository, "")
    branch = metadata.get("default_branch", "main")
    branch_info = _github_api(repository, "/branches/" + urllib.parse.quote(branch, safe=""))
    tree_sha = branch_info["commit"]["commit"]["tree"]["sha"]
    tree = _github_api(repository, "/git/trees/" + urllib.parse.quote(tree_sha, safe="") + "?recursive=1")
    prefix = path.strip("./").rstrip("/")
    files = [{"path": item["path"], "kind": "file"} for item in tree.get("tree", [])
             if item.get("type") == "blob" and (not prefix or item["path"].startswith(prefix + "/") or item["path"] == prefix)]
    return {"repository": repository, "default_branch": branch, "truncated": tree.get("truncated", False), "files": files[:4000]}

@mcp.tool()
def get_recent_commits(repository: str, limit: int = 5) -> dict:
    """Return recent commits from the repository's default branch."""
    if not 1 <= limit <= 10:
        raise ValueError("Commit limit must be between 1 and 10.")
    commits = _github_api(repository, f"/commits?per_page={limit}")
    if not isinstance(commits, list):
        raise ValueError("GitHub returned an unexpected commit history response.")
    recent_commits = []
    for item in commits:
        commit = item.get("commit", {})
        message_lines = commit.get("message", "").splitlines()
        author = commit.get("author") or {}
        recent_commits.append({
            "sha": item.get("sha", "")[:7],
            "message": message_lines[0] if message_lines else "",
            "author": author.get("name"),
            "date": author.get("date"),
            "url": item.get("html_url"),
        })
    return {"commits": recent_commits}

@mcp.tool()
def get_recent_workflow_runs(repository: str, limit: int = 5) -> dict:
    """Return actual recent GitHub Actions runs, or explain when none are available."""
    if not 1 <= limit <= 10:
        raise ValueError("Workflow run limit must be between 1 and 10.")
    try:
        result = _github_api(repository, f"/actions/runs?per_page={limit}")
    except ValueError as exc:
        if "not found" in str(exc).lower():
            return {"available": False, "reason": "No accessible GitHub Actions workflow runs were found."}
        raise
    if not isinstance(result, dict):
        raise ValueError("GitHub returned an unexpected workflow runs response.")
    return {
        "available": True,
        "workflow_runs": [
            {
                "name": item.get("name"),
                "workflow": item.get("path"),
                "event": item.get("event"),
                "status": item.get("status"),
                "conclusion": item.get("conclusion"),
                "branch": item.get("head_branch"),
                "commit": (item.get("head_sha") or "")[:7],
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "url": item.get("html_url"),
            }
            for item in result.get("workflow_runs", [])
        ],
    }

@mcp.tool()
def get_code_scanning_alerts(repository: str, limit: int = 50) -> dict:
    """Fetch real open GitHub Code Scanning alerts; this does not run a new scan."""
    if not 1 <= limit <= 100:
        raise ValueError("Code scanning alert limit must be between 1 and 100.")
    try:
        alerts = _github_api(repository, f"/code-scanning/alerts?state=open&per_page={limit}")
    except ValueError as exc:
        reason = str(exc)
        lowered = reason.lower()
        if "not found" in lowered:
            return {
                "available": False,
                "source": "GitHub Code Scanning API",
                "reason": "No accessible code-scanning analyses were found. Code scanning may not be enabled or no analysis has completed.",
            }
        if "denied access" in lowered or "authentication failed" in lowered:
            return {
                "available": False,
                "source": "GitHub Code Scanning API",
                "reason": (
                    "GitHub did not allow access to code-scanning alerts. Grant the token "
                    "Code scanning alerts: read access and verify it can access this repository."
                ),
            }
        raise
    if not isinstance(alerts, list):
        raise ValueError("GitHub returned an unexpected code-scanning alerts response.")
    findings = []
    for alert in alerts:
        rule = alert.get("rule") or {}
        instance = alert.get("most_recent_instance") or {}
        location = instance.get("location") or {}
        findings.append({
            "number": alert.get("number"),
            "state": alert.get("state"),
            "rule_id": rule.get("id"),
            "description": rule.get("description"),
            "severity": rule.get("severity"),
            "security_severity_level": rule.get("security_severity_level"),
            "tool": (alert.get("tool") or {}).get("name"),
            "path": location.get("path"),
            "start_line": location.get("start_line"),
            "end_line": location.get("end_line"),
            "message": (instance.get("message") or {}).get("text"),
            "html_url": alert.get("html_url"),
            "created_at": alert.get("created_at"),
            "updated_at": alert.get("updated_at"),
        })
    return {
        "available": True,
        "source": "GitHub Code Scanning API",
        "state_filter": "open",
        "total_count": len(findings),
        "limit": limit,
        "truncated": len(findings) == limit,
        "findings": findings,
    }

@mcp.tool()
def get_file_content(repository: str, path: str) -> dict:
    """Return actual text content for one tracked GitHub file."""
    item = _github_api(repository, "/contents/" + urllib.parse.quote(path, safe="/"))
    if item.get("type") != "file" or item.get("encoding") != "base64":
        return {"path": path, "found": False, "content": "", "reason": "GitHub did not return text content."}
    try:
        content = base64.b64decode(item.get("content", "")).decode("utf-8")
    except UnicodeDecodeError:
        return {"path": path, "found": False, "content": "", "reason": "File is not UTF-8 text."}
    return {"path": path, "found": True, "content": content[:40000]}

if __name__ == "__main__":
    mcp.run(transport="stdio")
