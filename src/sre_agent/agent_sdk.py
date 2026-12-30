"""Same SRE agent, written with the OpenAI Agents SDK.

Compare with agent.py: the SDK now owns the tool-calling loop, the MCP
connection and the tool schema conversion.
"""

import asyncio
import sys

from agents import Agent, Runner, set_tracing_disabled
from agents.mcp import MCPServerStdio

# Reuse the pieces the hand-written agent already defines.
from agent import MAX_STEPS, MODEL, SERVER_PATH, SYSTEM_PROMPT

# Traces would be uploaded to the OpenAI dashboard and contain pod names and logs.
# Keep them off for now; Langfuse can replace this later.
set_tracing_disabled(True)


async def ask(question: str) -> str:
    async with MCPServerStdio(
        name="k8s-sre",
        params={"command": sys.executable, "args": [str(SERVER_PATH)]},
        cache_tools_list=True,
        client_session_timeout_seconds=30,  # default is 5s; cluster calls can be slower
    ) as server:
        agent = Agent(
            name="SRE Agent",
            instructions=SYSTEM_PROMPT,
            model=MODEL,
            mcp_servers=[server],
        )
        result = await Runner.run(agent, question, max_turns=MAX_STEPS)

        # Show which tools the agent used, in order.
        for item in result.new_items:
            if item.type == "tool_call_item":
                raw = item.raw_item
                print(f"[tool] {raw.name}({raw.arguments})", file=sys.stderr)

        return str(result.final_output)


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "How healthy is my cluster?"
    print(asyncio.run(ask(question)))
