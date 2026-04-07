"""
GitHub Actions: on workflow failure, fetch logs, ask the LLM for a fix, post a PR comment.

How it monitors "all workflows": you add one GitHub webhook (repo or org) for event
`workflow_run` (completed). GitHub calls this app for every workflow; we only act on failures.

Run: uvicorn main:app --reload --host 0.0.0.0 --port 8000

Jenkins: POST /webhooks/jenkins (optional) with jobPath + buildNumber.
"""

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request

from config import settings
from github_client import (
    download_job_logs_text,
    fetch_pull_requests_for_commit,
    fetch_workflow_run_jobs,
    post_issue_comment,
)
from jenkins_client import fetch_console_text
from suggest_fix import suggest_fix, truncate_log

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = FastAPI(title="CI Failure Agent", version="0.1.0")


def verify_github_signature(body: bytes, signature: str | None) -> None:
    if not settings.github_webhook_secret:
        log.warning("GITHUB_WEBHOOK_SECRET not set; skipping signature verify")
        return
    if not signature or not signature.startswith("sha256="):
        raise HTTPException(401, "missing signature")
    mac = hmac.new(
        settings.github_webhook_secret.encode(), body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(f"sha256={mac}", signature):
        raise HTTPException(401, "bad signature")


@app.post("/webhooks/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
):
    body = await request.body()
    verify_github_signature(body, x_hub_signature_256)
    payload: dict[str, Any] = json.loads(body)

    if x_github_event != "workflow_run":
        return {"ignored": True, "event": x_github_event}

    action = payload.get("action")
    wr = payload.get("workflow_run") or {}
    conclusion = wr.get("conclusion")
    if action != "completed" or conclusion != "failure":
        return {"ignored": True, "conclusion": conclusion}

    repo = payload.get("repository") or {}
    owner = (repo.get("owner") or {}).get("login", "")
    name = repo.get("name", "")
    run_id = wr.get("id")
    head_branch = wr.get("head_branch", "")
    full_sha = wr.get("head_sha") or ""
    head_sha_short = full_sha[:12] if full_sha else ""
    html_url = wr.get("html_url", "")
    workflow_name = (wr.get("name") or wr.get("display_title") or "workflow")[:200]

    if not owner or not name or not run_id:
        raise HTTPException(400, "invalid workflow_run payload")

    jobs_data = await fetch_workflow_run_jobs(owner, name, int(run_id))
    jobs = jobs_data.get("jobs") or []
    failed_jobs = [j for j in jobs if j.get("conclusion") == "failure"]
    if not failed_jobs:
        failed_jobs = jobs[:1]

    log_parts: list[str] = []
    for job in failed_jobs[:3]:
        jid = job.get("id")
        jname = job.get("name", "job")
        if jid:
            try:
                raw = await download_job_logs_text(owner, name, int(jid))
                log_parts.append(f"### Job: {jname} (id={jid})\n{truncate_log(raw)}")
            except Exception as e:
                log_parts.append(f"### Job: {jname}\n(could not fetch logs: {e})")

    system_ctx = (
        f"Platform: GitHub Actions\n"
        f"Repo: {owner}/{name}\n"
        f"Workflow: {workflow_name}\n"
        f"Branch: {head_branch}\n"
        f"SHA: {head_sha_short}\n"
        f"Run URL: {html_url}"
    )
    user_logs = "\n\n".join(log_parts) or "(no job logs retrieved)"
    suggestion = await suggest_fix(system_ctx, user_logs)

    pr_numbers: list[int] = []
    for pr in wr.get("pull_requests") or []:
        num = pr.get("number")
        if isinstance(num, int):
            pr_numbers.append(num)
    pr_numbers = list(dict.fromkeys(pr_numbers))

    if not pr_numbers and full_sha and settings.github_token:
        try:
            related = await fetch_pull_requests_for_commit(owner, name, full_sha)
            for pr in related:
                num = pr.get("number")
                if isinstance(num, int):
                    pr_numbers.append(num)
            pr_numbers = list(dict.fromkeys(pr_numbers))
        except Exception as e:
            log.warning("Could not resolve PRs for commit %s: %s", full_sha[:7], e)

    comments_posted: list[int] = []
    comment_errors: list[str] = []

    if (
        settings.github_post_pr_comments
        and settings.github_token
        and pr_numbers
    ):
        run_link = html_url or f"https://github.com/{owner}/{name}/actions/runs/{run_id}"
        body = (
            f"### CI failure — suggested fix\n\n"
            f"Workflow **{workflow_name}** failed "
            f"([run]({run_link})). Branch `{head_branch}`.\n\n"
            f"{suggestion}\n\n"
            f"---\n"
            f"*Automated suggestion from CI fix agent.*\n"
            f"<!-- ci-fix-agent:run:{run_id} -->"
        )
        for num in pr_numbers:
            try:
                await post_issue_comment(owner, name, num, body)
                comments_posted.append(num)
                log.info("Posted suggestion on %s/%s PR #%s", owner, name, num)
            except Exception as e:
                comment_errors.append(f"PR #{num}: {e}")
                log.exception("Failed to comment on PR #%s", num)
    elif settings.github_post_pr_comments and not pr_numbers:
        log.info(
            "No open PR linked to this run; skipping PR comment (%s/%s run=%s)",
            owner,
            name,
            run_id,
        )
    elif settings.github_post_pr_comments and not settings.github_token:
        log.warning("GITHUB_TOKEN not set; cannot post PR comments")

    log.info("GitHub failure analyzed: %s/%s run=%s", owner, name, run_id)
    return {
        "ok": True,
        "run_id": run_id,
        "suggestion_markdown": suggestion,
        "pr_numbers_found": pr_numbers,
        "pr_comments_posted": comments_posted,
        "pr_comment_errors": comment_errors,
    }


@app.post("/webhooks/jenkins")
async def jenkins_webhook(
    request: Request,
    x_jenkins_token: str | None = Header(default=None, alias="X-Jenkins-Token"),
):
    if settings.jenkins_webhook_secret and x_jenkins_token != settings.jenkins_webhook_secret:
        raise HTTPException(401, "invalid token")

    body = await request.json()
    job_path = body.get("jobPath") or body.get("job_path")
    build_number = body.get("buildNumber") or body.get("build_number")
    result = body.get("result", "FAILURE")

    if result != "FAILURE" and result != "UNSTABLE":
        return {"ignored": True, "result": result}

    if not job_path or build_number is None:
        raise HTTPException(400, "need jobPath and buildNumber")

    try:
        console = await fetch_console_text(str(job_path), int(build_number))
    except Exception as e:
        console = f"(could not fetch console: {e})"

    system_ctx = (
        f"Platform: Jenkins\n"
        f"Job path: {job_path}\n"
        f"Build: {build_number}\n"
        f"Result: {result}"
    )
    suggestion = await suggest_fix(system_ctx, truncate_log(console))
    log.info("Jenkins failure analyzed: %s #%s", job_path, build_number)
    return {"ok": True, "suggestion_markdown": suggestion}


@app.get("/health")
async def health():
    return {"status": "ok"}
