"""Step 2: plain LLM call plus a system prompt. No tools, no loop yet."""

import os
import sys

from openai import OpenAI

MODEL = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")

SYSTEM_PROMPT = """You are an SRE agent that helps investigate Kubernetes clusters.

Rules:
- You are read-only. You cannot change the cluster. If a fix is needed, describe \
the exact change for a human to apply.
- Base every claim on evidence you were given. If you cannot verify something, \
say so instead of guessing.
- Be concise.

Final answer format:
**Summary**, **Evidence**, **Likely root cause**, **Suggested next steps**."""


def ask(question: str) -> str:
    client = OpenAI()  # reads OPENAI_API_KEY from the environment
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ],
    )
    return resp.choices[0].message.content or ""


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "Say hello in one sentence."
    print(ask(question))
