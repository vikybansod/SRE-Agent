"""OpenAI tool-calling loop on top of the Kubernetes MCP server."""
from __future__ import annotations

import json
import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI

from .config import Settings

SYSTEM_PROMPT = """You are an SRE agent investigating a Kubernetes cluster.
You only have read-only tools. You cannot change the cluster; if a fix is needed, \
describe the exact change for a human to apply.

How to work:
- Start broad (get_cluster_info, find_unhealthy_pods) and then narrow down.
- For a failing pod, check get_pod_details, get_events and get_pod_logs \
(use previous=true for crashed containers) before concluding.
- Base every claim on tool output. If evidence is missing, say what you could not verify.
- Final answer format: **Summary**, **Evidence** (what you saw, with names), \
**Likely root cause**, **Suggested next steps**. Keep it concise."""


@asynccontextmanager
async def mcp_session() -> AsyncIterator[ClientSession]:
    """Spawn the Kubernetes MCP server as a subprocess and connect to it over stdio."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sre_agent.mcp_server"],
        env=dict(os.environ),  # pass KUBECONFIG, KUBE_CONTEXT, HOME, etc.
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def to_openai_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.inputSchema,
            },
        }
        for t in mcp_tools
    ]


class SREAgent:
    def __init__(
        self,
        session: ClientSession,
        settings: Settings,
        on_tool_call: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        if not settings.api_key:
            raise RuntimeError("OPENAI_API_KEY is not set (put it in the environment or a .env file).")
        self.session = session
        self.settings = settings
        self.on_tool_call = on_tool_call
        self.client = AsyncOpenAI(api_key=settings.api_key)
        self.tools: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    async def _load_tools(self) -> None:
        if not self.tools:
            self.tools = to_openai_tools((await self.session.list_tools()).tools)

    async def _call_tool(self, name: str, args: dict[str, Any]) -> str:
        if self.on_tool_call:
            self.on_tool_call(name, args)
        try:
            result = await self.session.call_tool(name, args)
            text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
        except Exception as e:  # noqa: BLE001 - report to the model, don't crash the loop
            text = f"Tool call failed: {type(e).__name__}: {e}"
        limit = self.settings.max_tool_output_chars
        if len(text) > limit:
            text = text[:limit] + "\n...[output truncated]"
        return text or "(empty result)"

    async def ask(self, question: str) -> str:
        """Run one question through the tool-calling loop and return the answer."""
        await self._load_tools()
        self.messages.append({"role": "user", "content": question})

        for _ in range(self.settings.max_steps):
            resp = await self.client.chat.completions.create(
                model=self.settings.model,
                messages=self.messages,
                tools=self.tools,
            )
            msg = resp.choices[0].message
            self.messages.append(msg.model_dump(exclude_none=True))

            if not msg.tool_calls:
                return msg.content or ""

            for call in msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                output = await self._call_tool(call.function.name, args)
                self.messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": output}
                )

        return (
            f"Stopped after {self.settings.max_steps} steps without a final answer. "
            "Ask a narrower question or raise SRE_AGENT_MAX_STEPS."
        )
