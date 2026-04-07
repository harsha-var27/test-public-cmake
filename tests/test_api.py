"""API tests with mocks — no GitHub, Jenkins, or OpenAI needed."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from config import settings
from main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_github_wrong_event_ignored():
    r = client.post(
        "/webhooks/github",
        headers={"X-GitHub-Event": "push"},
        json={},
    )
    assert r.status_code == 200
    assert r.json().get("ignored") is True


def test_github_success_run_ignored():
    payload = {
        "action": "completed",
        "workflow_run": {"conclusion": "success"},
        "repository": {"owner": {"login": "o"}, "name": "r"},
    }
    r = client.post(
        "/webhooks/github",
        headers={"X-GitHub-Event": "workflow_run"},
        json=payload,
    )
    assert r.status_code == 200
    assert r.json().get("ignored") is True


def test_github_failure_calls_llm_with_logs():
    payload = {
        "action": "completed",
        "workflow_run": {
            "id": 99,
            "conclusion": "failure",
            "head_branch": "main",
            "head_sha": "abc" * 20,
            "html_url": "https://github.com/o/r/actions/runs/99",
            "name": "CI",
        },
        "repository": {"owner": {"login": "o"}, "name": "r"},
    }
    jobs_payload = {
        "jobs": [
            {
                "id": 1001,
                "name": "build",
                "conclusion": "failure",
            }
        ]
    }
    fake_logs = "Error: tests failed\nexit code 1\n"

    with (
        patch("main.fetch_workflow_run_jobs", new_callable=AsyncMock) as m_jobs,
        patch("main.download_job_logs_text", new_callable=AsyncMock) as m_logs,
        patch("main.suggest_fix", new_callable=AsyncMock) as m_suggest,
        patch(
            "main.fetch_pull_requests_for_commit", new_callable=AsyncMock
        ) as m_prs,
    ):
        m_jobs.return_value = jobs_payload
        m_logs.return_value = fake_logs
        m_suggest.return_value = "## Fix\nDo X."
        m_prs.return_value = []

        r = client.post(
            "/webhooks/github",
            headers={"X-GitHub-Event": "workflow_run"},
            json=payload,
        )

    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["run_id"] == 99
    assert data["suggestion_markdown"] == "## Fix\nDo X."
    assert data["pr_comments_posted"] == []
    m_jobs.assert_awaited_once()
    m_logs.assert_awaited()
    m_suggest.assert_awaited_once()
    call_kw = m_suggest.await_args
    assert "GitHub Actions" in call_kw[0][0]
    assert fake_logs[:20] in call_kw[0][1]


def test_github_failure_posts_pr_comment_when_token_and_pr():
    payload = {
        "action": "completed",
        "workflow_run": {
            "id": 100,
            "conclusion": "failure",
            "head_branch": "feature",
            "head_sha": "abc" * 20,
            "html_url": "https://github.com/o/r/actions/runs/100",
            "name": "CI",
            "pull_requests": [{"number": 7}],
        },
        "repository": {"owner": {"login": "o"}, "name": "r"},
    }
    jobs_payload = {"jobs": [{"id": 2, "name": "build", "conclusion": "failure"}]}

    with (
        patch("main.fetch_workflow_run_jobs", new_callable=AsyncMock) as m_jobs,
        patch("main.download_job_logs_text", new_callable=AsyncMock) as m_logs,
        patch("main.suggest_fix", new_callable=AsyncMock) as m_suggest,
        patch("main.post_issue_comment", new_callable=AsyncMock) as m_post,
        patch.object(settings, "github_token", "test-token"),
        patch.object(settings, "github_post_pr_comments", True),
    ):
        m_jobs.return_value = jobs_payload
        m_logs.return_value = "log"
        m_suggest.return_value = "Fix it like this."
        m_post.return_value = {"id": 1}

        r = client.post(
            "/webhooks/github",
            headers={"X-GitHub-Event": "workflow_run"},
            json=payload,
        )

    assert r.status_code == 200
    data = r.json()
    assert data["pr_numbers_found"] == [7]
    assert data["pr_comments_posted"] == [7]
    m_post.assert_awaited_once()
    args, _kwargs = m_post.await_args
    assert args[0] == "o" and args[1] == "r" and args[2] == 7
    assert "Fix it like this." in args[3]
    assert "ci-fix-agent:run:100" in args[3]


def test_jenkins_success_ignored():
    r = client.post(
        "/webhooks/jenkins",
        json={"jobPath": "job/x", "buildNumber": 1, "result": "SUCCESS"},
    )
    assert r.status_code == 200
    assert r.json().get("ignored") is True


def test_jenkins_failure_uses_console():
    with (
        patch("main.fetch_console_text", new_callable=AsyncMock) as m_console,
        patch("main.suggest_fix", new_callable=AsyncMock) as m_suggest,
    ):
        m_console.return_value = "ERROR: maven failed"
        m_suggest.return_value = "Try Y"

        r = client.post(
            "/webhooks/jenkins",
            json={"jobPath": "job/my-pipeline", "buildNumber": 42, "result": "FAILURE"},
        )

    assert r.status_code == 200
    assert r.json()["suggestion_markdown"] == "Try Y"
    m_console.assert_awaited_once_with("job/my-pipeline", 42)
