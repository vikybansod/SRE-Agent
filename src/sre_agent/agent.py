"""Step 1: a plain LLM call. No system prompt, no tools, no loop yet."""

import os
import sys

from openai import OpenAI

MODEL = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")


def ask(question: str) -> str:
    client = OpenAI()  # reads OPENAI_API_KEY from the environment
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": question}],
    )
    return resp.choices[0].message.content or ""


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "Say hello in one sentence."
    print(ask(question))
