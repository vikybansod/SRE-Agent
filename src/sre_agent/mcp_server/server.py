"""
k8s-sre-mcp: a READ-ONLY MCP server that exposes Kubernetes cluster details
to an AI SRE agent.

Run (stdio, for Claude Desktop / Claude Code / any MCP client):
    python -m sre_agent.mcp_server

Env vars:
    KUBECONFIG       path to kubeconfig (default: ~/.kube/config)
    KUBE_CONTEXT     kubeconfig context to use (default: current-context)
    MAX_LOG_LINES    hard cap for pod log tail (default: 500)
"""

import os
from datetime import datetime, timezone
from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from mcp.server import MCPServer

mcp = MCPServer("k8s-sre")

# --------------------------------------------------------------------------- #
# Client setup
# --------------------------------------------------------------------------- #
def _load_config() -> None:
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config(context=os.getenv("KUBE_CONTEXT"))

_load_config()
core = client.CoreV1Api()
apps = client.AppsV1Api()
version_api = client.VersionApi()

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _err(e: Exception) -> dict[str, Any]:
    if isinstance(e, ApiException):
        return {"error": f"Kubernetes API error {e.status}: {e.reason}"}
    return {"error": f"{type(e).__name__}: {e}"}

# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def get_cluster_info() -> dict[str, Any]:
    """High-level cluster summary: server version, node count/readiness,
    namespace count, pod counts by phase. Start here."""
    try:
        v = version_api.get_code()
        nodes = core.list_node().items
        ns = core.list_namespace().items
        pods = core.list_pod_for_all_namespaces().items
        phases: dict[str, int] = {}
        for p in pods:
            phases[p.status.phase] = phases.get(p.status.phase, 0) + 1
        ready = 0
        for n in nodes:
            for c in n.status.conditions or []:
                if c.type == "Ready" and c.status == "True":
                    ready += 1
        return {
            "version": v.git_version,
            "platform": v.platform,
            "nodes_total": len(nodes),
            "nodes_ready": ready,
            "namespaces": len(ns),
            "pods_total": len(pods),
            "pods_by_phase": phases,
        }
    except Exception as e:
        return _err(e)

def main() -> None:
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
