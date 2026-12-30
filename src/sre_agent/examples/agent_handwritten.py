"""Reference only: the hand-written agent loop (no framework). Self-contained; run it by path."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI

MODEL = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")
MAX_STEPS = int(os.getenv("SRE_AGENT_MAX_STEPS", "10"))
MAX_TOOL_OUTPUT_CHARS = 20_000
SERVER_PATH = Path(__file__).parent.parent / "mcp_server" / "server.py"

SYSTEM_PROMPT = """You are an SRE agent that helps investigate Kubernetes clusters.

Rules:
- You are read-only. You cannot change the cluster. If a fix is needed, describe \
the exact change for a human to apply.
- Use your tools to gather evidence. Start broad (get_cluster_info, \
find_unhealthy_pods), then narrow down. For a failing pod, check get_pod_details, \
get_events and get_pod_logs (use previous=true for crashed containers) before \
concluding.
- Base every claim on tool output. If you cannot verify something, say so instead \
of guessing.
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


async def call_tool(session: ClientSession, name: str, args: dict) -> str:
    """Run one MCP tool. Errors go back to the model as text instead of crashing."""
    try:
        result = await session.call_tool(name, args)
        text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
    except Exception as e:
        text = f"Tool call failed: {type(e).__name__}: {e}"
    if len(text) > MAX_TOOL_OUTPUT_CHARS:
        text = text[:MAX_TOOL_OUTPUT_CHARS] + "\n...[output truncated]"
    return text or "(empty result)"


async def ask(question: str) -> str:
    # Start the MCP server as a subprocess and connect to it over stdio.
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        env=dict(os.environ),  # passes KUBECONFIG, KUBE_CONTEXT, HOME, ...
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = to_openai_tools((await session.list_tools()).tools)

            client = AsyncOpenAI()
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ]

            # The agent loop: model -> tool calls -> results -> model -> ...
            for step in range(1, MAX_STEPS + 1):
                resp = await client.chat.completions.create(
                    model=MODEL, messages=messages, tools=tools
                )
                msg = resp.choices[0].message
                messages.append(msg.model_dump(exclude_none=True))

                # No tool calls means the model has its final answer.
                if not msg.tool_calls:
                    return msg.content or ""

                for call in msg.tool_calls:
                    try:
                        args = json.loads(call.function.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    print(f"[step {step}] {call.function.name}({args})", file=sys.stderr)
                    output = await call_tool(session, call.function.name, args)
                    messages.append(
                        {"role": "tool", "tool_call_id": call.id, "content": output}
                    )

            return (
                f"Stopped after {MAX_STEPS} steps without a final answer. "
                "Ask a narrower question or raise SRE_AGENT_MAX_STEPS."
            )


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "How healthy is my cluster?"
    print(asyncio.run(ask(question)))
