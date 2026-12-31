"""Optional Langfuse tracing for the agent.

Tracing turns on when LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and a Langfuse URL
(LANGFUSE_BASE_URL, or the older LANGFUSE_HOST) are set. Otherwise the Agents SDK
tracing stays off, so pod names and logs are never uploaded to the OpenAI dashboard.
"""

import os
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from agents import set_trace_processors, set_tracing_disabled

_enabled = False


class TraceRun:
    """Handle for the current traced run. Set .output to the final answer."""

    output: str | None = None


def _warn(message: str) -> None:
    print(f"[tracing] {message}", file=sys.stderr)


def setup() -> bool:
    """Turn on Langfuse tracing if configured. Returns True when tracing is on."""
    global _enabled
    if _enabled:
        return True

    # Off by default: nothing is sent anywhere.
    set_tracing_disabled(True)

    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return False

    base_url = os.getenv("LANGFUSE_BASE_URL") or os.getenv("LANGFUSE_HOST")
    if not base_url:
        _warn("Langfuse keys are set but LANGFUSE_BASE_URL is missing; tracing is off.")
        return False
    # Newer Langfuse SDKs read LANGFUSE_BASE_URL, older ones LANGFUSE_HOST.
    os.environ["LANGFUSE_BASE_URL"] = base_url
    os.environ.setdefault("LANGFUSE_HOST", base_url)

    try:
        from langfuse import get_client
        from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor
    except ImportError as e:
        _warn(
            f"{e}. Run: uv add langfuse openinference-instrumentation-openai-agents. "
            "Tracing is off."
        )
        return False

    # Drop the SDK's default exporter (OpenAI dashboard) so Langfuse is the only
    # destination, then let the instrumentor register its own processor.
    set_tracing_disabled(False)
    set_trace_processors([])
    OpenAIAgentsInstrumentor().instrument()
    get_client()  # creates the Langfuse client from the environment

    _enabled = True
    return True


def flush() -> None:
    """Send any buffered traces. Call before the process exits."""
    if not _enabled:
        return
    from langfuse import get_client

    get_client().flush()


@contextmanager
def run_trace(
    name: str, question: str, tags: list[str] | None = None
) -> Iterator[TraceRun]:
    """Wrap one agent run in a named Langfuse trace with input, output and tags.

    The trace input is the question and the output is whatever you put in
    run.output. A tracing problem never breaks the agent: it only prints a warning.
    """
    run = TraceRun()
    if not _enabled:
        yield run
        return

    from langfuse import get_client, propagate_attributes

    stack = ExitStack()
    try:
        root = stack.enter_context(
            get_client().start_as_current_observation(
                as_type="span", name=name, input=question
            )
        )
        stack.enter_context(propagate_attributes(trace_name=name, tags=tags or []))
    except Exception as e:
        stack.close()
        _warn(f"could not start trace ({type(e).__name__}: {e}); continuing untraced.")
        yield run
        return

    def update(**fields) -> None:
        try:
            root.update(**fields)
        except Exception as e:
            _warn(f"could not update trace ({type(e).__name__}: {e}).")

    try:
        yield run
    except Exception as e:
        update(level="ERROR", status_message=f"{type(e).__name__}: {e}")
        raise
    else:
        if run.output is not None:
            update(output=run.output)
    finally:
        stack.close()
