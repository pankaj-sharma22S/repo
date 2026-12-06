import io
import json
import urllib.error

import pytest

from mcp_server import server


def test_github_api_sends_configured_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            return b'{"default_branch":"main"}'

    def fake_urlopen(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(server.urllib.request, "urlopen", fake_urlopen)

    assert server._github_api("owner/repo", "") == {"default_branch": "main"}
    assert captured["authorization"].startswith("Bearer ")
    assert len(captured["authorization"]) > len("Bearer ")
    assert captured["timeout"] == 20


def test_github_api_explains_missing_repository_permission(monkeypatch):
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(
        urllib.error.HTTPError(
            "https://api.github.com/repos/owner/repo",
            403,
            "Forbidden",
            {},
            io.BytesIO(json.dumps({"message": "Resource not accessible by personal access token"}).encode()),
        )
    ))

    with pytest.raises(ValueError, match="Contents: read permission"):
        server._github_api("owner/repo", "")


def test_github_api_identifies_rate_limit(monkeypatch):
    headers = {"X-RateLimit-Remaining": "0"}
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(
        urllib.error.HTTPError(
            "https://api.github.com/repos/owner/repo",
            403,
            "Forbidden",
            headers,
            io.BytesIO(b'{"message":"API rate limit exceeded"}'),
        )
    ))

    with pytest.raises(ValueError, match="rate limit reached"):
        server._github_api("owner/repo", "")


def test_github_api_explains_temporary_service_unavailable(monkeypatch):
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(
        urllib.error.HTTPError(
            "https://api.github.com/repos/owner/repo",
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b'{"message":"Service temporarily unavailable"}'),
        )
    ))

    with pytest.raises(ValueError, match="temporarily unavailable.*githubstatus.com"):
        server._github_api("owner/repo", "")


def test_repository_tools_return_live_api_fields(monkeypatch):
    def fake_api(repository, path):
        if path == "":
            return {
                "full_name": repository,
                "description": "Repository description",
                "visibility": "public",
                "default_branch": "main",
                "language": "Python",
                "topics": ["analysis"],
                "stargazers_count": 7,
                "forks_count": 2,
                "open_issues_count": 1,
                "license": {"spdx_id": "MIT"},
                "html_url": "https://github.com/owner/repo",
            }
        if path == "/commits?per_page=5":
            return [{
                "sha": "abcdef123456",
                "commit": {"message": "Add actual commit\nDetails", "author": {"name": "Contributor", "date": "2026-10-22"}},
                "html_url": "https://github.com/owner/repo/commit/abcdef123456",
            }]
        if path == "/actions/runs?per_page=5":
            return {"workflow_runs": [{
                "name": "CI", "path": ".github/workflows/ci.yml", "event": "push",
                "status": "completed", "conclusion": "success", "head_branch": "main",
                "head_sha": "abcdef123456", "created_at": "2026-10-22", "html_url": "https://github.com/owner/repo/actions/runs/1",
            }]}
        if path == "/code-scanning/alerts?state=open&per_page=50":
            return [{
                "number": 8,
                "state": "open",
                "rule": {
                    "id": "py/sql-injection",
                    "description": "User-controlled input reaches a SQL query.",
                    "severity": "error",
                    "security_severity_level": "high",
                },
                "tool": {"name": "CodeQL"},
                "most_recent_instance": {
                    "location": {"path": "src/db.py", "start_line": 24, "end_line": 25},
                    "message": {"text": "Untrusted input is used in a database query."},
                },
                "html_url": "https://github.com/owner/repo/security/code-scanning/8",
                "created_at": "2026-10-22",
                "updated_at": "2026-10-22",
            }]
        raise AssertionError(f"Unexpected GitHub API path: {path}")

    monkeypatch.setattr(server, "_github_api", fake_api)

    repository = server.get_repository_info("owner/repo")
    commits = server.get_recent_commits("owner/repo")
    runs = server.get_recent_workflow_runs("owner/repo")
    scan = server.get_code_scanning_alerts("owner/repo")

    assert repository["description"] == "Repository description"
    assert repository["license"] == "MIT"
    assert commits["commits"][0]["sha"] == "abcdef1"
    assert commits["commits"][0]["message"] == "Add actual commit"
    assert runs["workflow_runs"][0]["conclusion"] == "success"
    assert scan["available"] is True
    assert scan["findings"][0]["tool"] == "CodeQL"
    assert scan["findings"][0]["path"] == "src/db.py"
    assert scan["findings"][0]["start_line"] == 24


def test_code_scanning_tool_reports_unconfigured_scan_as_unavailable(monkeypatch):
    monkeypatch.setattr(
        server,
        "_github_api",
        lambda repository, path: (_ for _ in ()).throw(ValueError("GitHub repository or file not found: owner/repo")),
    )

    result = server.get_code_scanning_alerts("owner/repo")

    assert result["available"] is False
    assert "not be enabled" in result["reason"]
