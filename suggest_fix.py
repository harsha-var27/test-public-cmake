"""Call an LLM with failure context. Swap provider here if needed."""

from config import settings


def truncate_log(text: str, max_chars: int = 24_000) -> str:
    if len(text) <= max_chars:
        return text
    head = text[: max_chars // 2]
    tail = text[-max_chars // 2 :]
    return f"{head}\n\n... [truncated {len(text) - max_chars} chars] ...\n\n{tail}"


async def suggest_fix(system_context: str, user_payload: str) -> str:
    """
    system_context: repo/workflow names, branch, commit, etc.
    user_payload: failing step + logs (truncated).
    """
    if not settings.openai_api_key:
        return (
            "Set OPENAI_API_KEY in .env to enable suggestions. "
            f"Context received ({len(user_payload)} chars of logs)."
        )

    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=settings.openai_api_key)
    resp = await client.chat.completions.create(
        model=settings.openai_model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a senior CI/CD engineer. Given a failed pipeline log, "
                    "identify the most likely root cause and give concrete fix steps "
                    "(file names, YAML/Jenkinsfile snippets, commands). "
                    "Be concise; use markdown with headings."
                ),
            },
            {
                "role": "user",
                "content": f"## Run context\n{system_context}\n\n## Logs\n{user_payload}",
            },
        ],
        temperature=0.2,
    )
    choice = resp.choices[0]
    return choice.message.content or "(empty model response)"
