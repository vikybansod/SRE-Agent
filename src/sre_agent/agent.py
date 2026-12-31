"""The SRE agent, built on the OpenAI Agents SDK.

Core logic only: no printing and no argument parsing, so a CLI, an API or a UI
can all call it.
"""

import os
import sys
from collections.abc import Callable

from agents import Agent, Runner, function_tool
from agents.mcp import MCPServerStdio

from sre_agent import tracing
from sre_agent.config import settings
from sre_agent.prompts import SYSTEM_PROMPT

# Langfuse tracing if configured; otherwise tracing stays off (see tracing.py).
# config is imported first so .env is loaded before this runs.
tracing.setup()


def _mcp_server() -> MCPServerStdio:
    """The Kubernetes MCP server, started as a subprocess over stdio."""
    return MCPServerStdio(
        name="k8s-sre",
        params={
            "command": sys.executable,
            "args": [str(settings.server_path)],
            "env": dict(os.environ),  # passes KUBECONFIG, KUBE_CONTEXT, HOME, ...
        },
        cache_tools_list=True,
        client_session_timeout_seconds=30,  # default is 5s; cluster calls can be slower
    )


async def ask(
    question: str,
    on_tool_call: Callable[[str, str], None] | None = None,
) -> str:
    """Run one question through the agent and return the final answer.

    on_tool_call(name, arguments) is called for each tool the agent used, after
    the run finishes.
    """
    # One Langfuse trace per question: named, tagged, with the question as input
    # and the final answer as output (no-op when tracing is off).
    tags = ["sre-agent", f"model:{settings.model}"]
    with tracing.run_trace("sre-agent ask", question, tags=tags) as run:
        async with _mcp_server() as server:
            agent = Agent(
                name="SRE Agent",
                instructions=SYSTEM_PROMPT,
                model=settings.model,
                mcp_servers=[server],
            )
            result = await Runner.run(agent, question, max_turns=settings.max_steps)
        answer = str(result.final_output)
        run.output = answer

    if on_tool_call:
        for item in result.new_items:
            if item.type == "tool_call_item":
                on_tool_call(item.raw_item.name, item.raw_item.arguments)

    return answer


async def list_tools() -> list[tuple[str, str]]:
    """Return (name, description) for every tool the MCP server offers."""
    async with _mcp_server() as server:
        tools = await server.list_tools()
    return [(t.name, (t.description or "").split("\n")[0]) for t in tools]
