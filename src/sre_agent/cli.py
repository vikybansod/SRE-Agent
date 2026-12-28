"""Command line interface: `sre-agent ask|chat|tools|serve-mcp`."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markdown import Markdown

from .agent import SREAgent, mcp_session
from .config import Settings

app = typer.Typer(help="SRE agent for Kubernetes (OpenAI + read-only MCP tools).", no_args_is_help=True)
out = Console()
err = Console(stderr=True)

ModelOpt = Annotated[str | None, typer.Option("--model", "-m", help="OpenAI model (default: $SRE_AGENT_MODEL).")]
QuietOpt = Annotated[bool, typer.Option("--quiet", "-q", help="Hide tool-call trace.")]


def _settings(model: str | None) -> Settings:
    s = Settings()
    s = replace(s, model=model) if model else s
    if not s.api_key:
        err.print("[red]OPENAI_API_KEY is not set (environment variable or .env file).[/red]")
        raise typer.Exit(1)
    return s


def _trace(quiet: bool):
    if quiet:
        return None

    def show(name: str, args: dict[str, Any]) -> None:
        err.print(f"[dim]-> {name}({json.dumps(args)})[/dim]")

    return show


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="What to investigate.")],
    model: ModelOpt = None,
    quiet: QuietOpt = False,
) -> None:
    """Ask one question and print the answer."""

    settings = _settings(model)

    async def run() -> None:
        async with mcp_session() as session:
            agent = SREAgent(session, settings, _trace(quiet))
            out.print(Markdown(await agent.ask(question)))

    _run(run())


@app.command()
def chat(model: ModelOpt = None, quiet: QuietOpt = False) -> None:
    """Interactive session (keeps conversation context). Type 'exit' to quit."""

    settings = _settings(model)

    async def run() -> None:
        async with mcp_session() as session:
            agent = SREAgent(session, settings, _trace(quiet))
            out.print("[bold]SRE agent[/bold] - read-only. 'exit' to quit.")
            while True:
                try:
                    q = (await asyncio.to_thread(input, "\nsre> ")).strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if q.lower() in {"exit", "quit"}:
                    break
                if q:
                    out.print(Markdown(await agent.ask(q)))

    _run(run())


@app.command()
def tools() -> None:
    """List the Kubernetes MCP tools (no OpenAI key needed)."""

    async def run() -> None:
        async with mcp_session() as session:
            for t in (await session.list_tools()).tools:
                first_line = (t.description or "").strip().splitlines()[0] if t.description else ""
                out.print(f"[bold]{t.name}[/bold]  {first_line}")

    _run(run())


@app.command("serve-mcp")
def serve_mcp() -> None:
    """Run the Kubernetes MCP server over stdio (for Claude Desktop, MCP Inspector, etc.)."""
    from .mcp_server.server import main

    main()


def _run(coro) -> None:
    try:
        asyncio.run(coro)
    except RuntimeError as e:
        err.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e


if __name__ == "__main__":
    app()
