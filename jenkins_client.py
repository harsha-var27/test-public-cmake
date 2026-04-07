"""Fetch console output from Jenkins REST API."""

import base64

import httpx

from config import settings


def _auth_header() -> dict[str, str]:
    if not settings.jenkins_user or not settings.jenkins_token:
        return {}
    raw = f"{settings.jenkins_user}:{settings.jenkins_token}".encode()
    return {"Authorization": f"Basic {base64.b64encode(raw).decode()}"}


async def fetch_console_text(job_path: str, build_number: int) -> str:
    """
    job_path: URL-encoded path, e.g. 'job/my-folder/job/my-pipeline'
    """
    base = settings.jenkins_url.rstrip("/")
    url = f"{base}/{job_path}/{build_number}/consoleText"
    headers = _auth_header()
    async with httpx.AsyncClient(timeout=120.0) as client:
        r = await client.get(url, headers=headers)
        r.raise_for_status()
        return r.text
