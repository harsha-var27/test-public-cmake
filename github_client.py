"""Fetch workflow run logs and post PR comments via GitHub API."""

import httpx

from config import settings


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


async def fetch_workflow_run_jobs(owner: str, repo: str, run_id: int) -> dict:
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/runs/{run_id}/jobs"
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.get(url, headers=_github_headers())
        r.raise_for_status()
        return r.json()


async def download_job_logs_text(owner: str, repo: str, job_id: int) -> str:
    """Returns plain-text log (GitHub redirects to signed URL)."""
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/jobs/{job_id}/logs"
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        r = await client.get(url, headers=_github_headers())
        r.raise_for_status()
        return r.text


async def fetch_pull_requests_for_commit(
    owner: str, repo: str, commit_sha: str
) -> list[dict]:
    """PRs that contain this commit (when webhook payload omits pull_requests)."""
    if not commit_sha:
        return []
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/{commit_sha}/pulls"
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.get(url, headers=_github_headers())
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []


async def post_issue_comment(
    owner: str, repo: str, issue_number: int, body: str
) -> dict:
    """PRs use the same issue comment API."""
    url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/comments"
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post(
            url,
            headers=_github_headers(),
            json={"body": body},
        )
        r.raise_for_status()
        return r.json()
