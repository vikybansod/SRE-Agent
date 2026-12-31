"""Command-line interface. Thin layer over sre_agent.agent."""

import asyncio
import os

import typer

from sre_agent import agent, tracing

app = typer.Typer(help="Read-only SRE agent for Kubernetes.", no_args_is_help=True)


def _require_api_key() -> None:
    if not os.getenv("OPENAI_API_KEY"):
        typer.echo(
            "OPENAI_API_KEY is not set (put it in the environment or a .env file).",
            err=True,
        )
        raise typer.Exit(code=1)


@app.command()
def ask(question: str = typer.Argument(..., help="What to investigate.")) -> None:
    """Ask the agent a question about the cluster."""
    _require_api_key()

    def show(name: str, arguments: str) -> None:
        typer.echo(f"[tool] {name}({arguments})", err=True)

    try:
        typer.echo(asyncio.run(agent.ask(question, on_tool_call=show)))
    finally:
        tracing.flush()  # the CLI exits right away, so send buffered traces first


@app.command()
def tools() -> None:
    """List the tools the MCP server offers."""
    for name, description in asyncio.run(agent.list_tools()):
        typer.echo(f"{name}: {description}")


@app.command("serve-mcp")
def serve_mcp() -> None:
    """Run the Kubernetes MCP server on stdio."""
    from sre_agent.mcp_server.server import main

    main()


if __name__ == "__main__":
    app()
