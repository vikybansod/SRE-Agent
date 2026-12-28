"""Step 3: system prompt + MCP tools, one round of tool calls (no loop yet)."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI

MODEL = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")
SERVER_PATH = Path(__file__).parent / "mcp_server" / "server.py"

SYSTEM_PROMPT = """You are an SRE agent that helps investigate Kubernetes clusters.

Rules:
- You are read-only. You cannot change the cluster. If a fix is needed, describe \
the exact change for a human to apply.
- Use your tools to gather evidence. Base every claim on tool output. If you \
cannot verify something, say so instead of guessing.
- Be concise.

Final answer format:
**Summary**, **Evidence**, **Likely root cause**, **Suggested next steps**."""


def to_openai_tools(mcp_tools) -> list[dict]:
    """Convert MCP tool definitions into OpenAI function-calling format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.input_schema,
            },
        }
        for t in mcp_tools
    ]


async def ask(question: str) -> str:
    # 1. Start your MCP server as a subprocess and connect to it over stdio.
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        env=dict(os.environ),  # passes KUBECONFIG, KUBE_CONTEXT, HOME, ...
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 2. Ask the server which tools it has.
            tools = to_openai_tools((await session.list_tools()).tools)

            client = AsyncOpenAI()
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ]

            # 3. First model call: the model may ask to use tools.
            resp = await client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools
            )
            msg = resp.choices[0].message

            if not msg.tool_calls:
                return msg.content or ""

            # 4. Run each requested tool through MCP and collect the results.
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                args = json.loads(call.function.arguments or "{}")
                print(f"[tool] {call.function.name}({args})")
                result = await session.call_tool(call.function.name, args)
                text = "\n".join(
                    c.text for c in result.content if getattr(c, "text", None)
                )
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": text}
                )

            # 5. Second model call: the model reads the results and answers.
            final = await client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools
            )
            return final.choices[0].message.content or ""


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "How healthy is my cluster?"
    print(asyncio.run(ask(question)))