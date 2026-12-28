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
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("k8s-sre", log_level="WARNING")

MAX_LOG_LINES = int(os.getenv("MAX_LOG_LINES", "500"))
MAX_LOG_CHARS = 20_000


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
def _age(ts: datetime | None) -> str:
    if ts is None:
        return "unknown"
    secs = int((datetime.now(timezone.utc) - ts).total_seconds())
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _err(e: Exception) -> dict[str, Any]:
    if isinstance(e, ApiException):
        return {"error": f"Kubernetes API error {e.status}: {e.reason}"}
    return {"error": f"{type(e).__name__}: {e}"}


def _container_summary(pod: client.V1Pod) -> list[dict[str, Any]]:
    out = []
    for cs in pod.status.container_statuses or []:
        state, reason = "unknown", None
        if cs.state.running:
            state = "running"
        elif cs.state.waiting:
            state, reason = "waiting", cs.state.waiting.reason
        elif cs.state.terminated:
            state, reason = "terminated", cs.state.terminated.reason
        last = None
        if cs.last_state and cs.last_state.terminated:
            t = cs.last_state.terminated
            last = {
                "reason": t.reason,
                "exit_code": t.exit_code,
                "finished": _age(t.finished_at) + " ago" if t.finished_at else None,
            }
        out.append(
            {
                "name": cs.name,
                "ready": cs.ready,
                "restarts": cs.restart_count,
                "state": state,
                "reason": reason,
                "last_termination": last,
                "image": cs.image,
            }
        )
    return out


def _pod_row(pod: client.V1Pod) -> dict[str, Any]:
    containers = _container_summary(pod)
    return {
        "namespace": pod.metadata.namespace,
        "name": pod.metadata.name,
        "phase": pod.status.phase,
        "node": pod.spec.node_name,
        "age": _age(pod.metadata.creation_timestamp),
        "restarts": sum(c["restarts"] for c in containers),
        "ready": f"{sum(1 for c in containers if c['ready'])}/{len(pod.spec.containers)}",
        "problems": sorted(
            {c["reason"] for c in containers if c["reason"] and c["state"] != "running"}
        ),
    }


def _is_unhealthy(pod: client.V1Pod, restart_threshold: int) -> bool:
    if pod.status.phase in ("Failed", "Unknown"):
        return True
    if pod.status.phase == "Pending":
        return True
    for c in _container_summary(pod):
        if c["state"] == "waiting" and c["reason"] not in (None, "ContainerCreating"):
            return True
        if c["state"] == "terminated" and c["reason"] != "Completed":
            return True
        if c["restarts"] >= restart_threshold:
            return True
        if not c["ready"] and pod.status.phase == "Running":
            return True
    return False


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
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_namespaces() -> list[dict[str, Any]] | dict[str, Any]:
    """List all namespaces with status and age."""
    try:
        return [
            {
                "name": n.metadata.name,
                "status": n.status.phase,
                "age": _age(n.metadata.creation_timestamp),
            }
            for n in core.list_namespace().items
        ]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_nodes() -> list[dict[str, Any]] | dict[str, Any]:
    """List nodes with readiness, pressure conditions, capacity/allocatable,
    kubelet version and taints."""
    try:
        rows = []
        for n in core.list_node().items:
            conds = {c.type: c.status for c in n.status.conditions or []}
            pressure = [
                t
                for t in ("MemoryPressure", "DiskPressure", "PIDPressure")
                if conds.get(t) == "True"
            ]
            rows.append(
                {
                    "name": n.metadata.name,
                    "ready": conds.get("Ready") == "True",
                    "pressure": pressure,
                    "age": _age(n.metadata.creation_timestamp),
                    "kubelet": n.status.node_info.kubelet_version,
                    "os_image": n.status.node_info.os_image,
                    "capacity": dict(n.status.capacity or {}),
                    "allocatable": dict(n.status.allocatable or {}),
                    "taints": [
                        f"{t.key}={t.value}:{t.effect}" for t in n.spec.taints or []
                    ],
                    "unschedulable": bool(n.spec.unschedulable),
                }
            )
        return rows
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_pods(
    namespace: str | None = None,
    label_selector: str | None = None,
    field_selector: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]] | dict[str, Any]:
    """List pods (one compact row each). Omit namespace for all namespaces.
    label_selector e.g. 'app=payment'; field_selector e.g. 'spec.nodeName=node-1'."""
    try:
        kw = dict(
            label_selector=label_selector or "",
            field_selector=field_selector or "",
            limit=limit,
        )
        res = (
            core.list_namespaced_pod(namespace, **kw)
            if namespace
            else core.list_pod_for_all_namespaces(**kw)
        )
        return [_pod_row(p) for p in res.items]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def find_unhealthy_pods(
    namespace: str | None = None, restart_threshold: int = 3
) -> list[dict[str, Any]] | dict[str, Any]:
    """Find pods that are Pending/Failed, CrashLoopBackOff, ImagePullBackOff,
    OOMKilled, not Ready, or restarting >= restart_threshold times.
    Best first call when investigating an incident."""
    try:
        res = (
            core.list_namespaced_pod(namespace)
            if namespace
            else core.list_pod_for_all_namespaces()
        )
        out = []
        for p in res.items:
            if _is_unhealthy(p, restart_threshold):
                row = _pod_row(p)
                row["containers"] = _container_summary(p)
                out.append(row)
        return out
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_pod_details(namespace: str, name: str) -> dict[str, Any]:
    """Detailed pod view: containers (state, restarts, last termination reason,
    resource requests/limits), conditions, owner, node, labels, and the pod's
    recent events. Secrets/env values are NOT returned."""
    try:
        p = core.read_namespaced_pod(name, namespace)
        specs = []
        for c in p.spec.containers:
            r = c.resources
            specs.append(
                {
                    "name": c.name,
                    "image": c.image,
                    "requests": (r.requests if r else None),
                    "limits": (r.limits if r else None),
                    "has_liveness_probe": c.liveness_probe is not None,
                    "has_readiness_probe": c.readiness_probe is not None,
                }
            )
        events = core.list_namespaced_event(
            namespace, field_selector=f"involvedObject.name={name}"
        ).items
        events.sort(key=lambda e: e.last_timestamp or e.event_time or e.metadata.creation_timestamp)
        return {
            **_pod_row(p),
            "labels": p.metadata.labels,
            "owner": [
                f"{o.kind}/{o.name}" for o in p.metadata.owner_references or []
            ],
            "service_account": p.spec.service_account_name,
            "qos_class": p.status.qos_class,
            "conditions": [
                {"type": c.type, "status": c.status, "reason": c.reason, "message": c.message}
                for c in p.status.conditions or []
            ],
            "container_specs": specs,
            "container_status": _container_summary(p),
            "events": [
                {
                    "type": e.type,
                    "reason": e.reason,
                    "message": e.message,
                    "count": e.count,
                }
                for e in events[-20:]
            ],
        }
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_pod_logs(
    namespace: str,
    name: str,
    container: str | None = None,
    tail_lines: int = 100,
    previous: bool = False,
    since_seconds: int | None = None,
) -> str | dict[str, Any]:
    """Fetch pod logs. Use previous=True to get logs from the last crashed
    container instance. tail_lines is capped (MAX_LOG_LINES)."""
    try:
        text = core.read_namespaced_pod_log(
            name,
            namespace,
            container=container,
            tail_lines=min(tail_lines, MAX_LOG_LINES),
            previous=previous,
            since_seconds=since_seconds,
        )
        if len(text) > MAX_LOG_CHARS:
            text = "...[truncated]...\n" + text[-MAX_LOG_CHARS:]
        return text or "(no log output)"
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_events(
    namespace: str | None = None,
    warnings_only: bool = True,
    involved_object: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]] | dict[str, Any]:
    """Recent cluster events, newest last. Defaults to Warning events only
    (FailedScheduling, BackOff, FailedMount, Unhealthy, OOMKilling...)."""
    try:
        fs = []
        if warnings_only:
            fs.append("type=Warning")
        if involved_object:
            fs.append(f"involvedObject.name={involved_object}")
        kw = dict(field_selector=",".join(fs))
        res = (
            core.list_namespaced_event(namespace, **kw)
            if namespace
            else core.list_event_for_all_namespaces(**kw)
        )
        items = sorted(
            res.items,
            key=lambda e: e.last_timestamp or e.event_time or e.metadata.creation_timestamp,
        )[-limit:]
        return [
            {
                "namespace": e.metadata.namespace,
                "type": e.type,
                "reason": e.reason,
                "object": f"{e.involved_object.kind}/{e.involved_object.name}",
                "message": e.message,
                "count": e.count,
                "age": _age(e.last_timestamp or e.metadata.creation_timestamp),
            }
            for e in items
        ]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_deployments(namespace: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
    """List deployments with desired/ready/available replicas and rollout
    conditions. Flags deployments that are not fully available."""
    try:
        res = (
            apps.list_namespaced_deployment(namespace)
            if namespace
            else apps.list_deployment_for_all_namespaces()
        )
        rows = []
        for d in res.items:
            desired = d.spec.replicas or 0
            ready = d.status.ready_replicas or 0
            rows.append(
                {
                    "namespace": d.metadata.namespace,
                    "name": d.metadata.name,
                    "desired": desired,
                    "ready": ready,
                    "available": d.status.available_replicas or 0,
                    "healthy": ready == desired,
                    "age": _age(d.metadata.creation_timestamp),
                    "conditions": [
                        {"type": c.type, "status": c.status, "reason": c.reason}
                        for c in d.status.conditions or []
                    ],
                }
            )
        return rows
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def list_services(namespace: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
    """List services with type, cluster IP, ports and selector, plus the number
    of ready endpoints (0 endpoints on a selector-based service = routing problem)."""
    try:
        res = (
            core.list_namespaced_service(namespace)
            if namespace
            else core.list_service_for_all_namespaces()
        )
        rows = []
        for s in res.items:
            try:
                ep = core.read_namespaced_endpoints(s.metadata.name, s.metadata.namespace)
                ready = sum(len(sub.addresses or []) for sub in ep.subsets or [])
            except ApiException:
                ready = None
            rows.append(
                {
                    "namespace": s.metadata.namespace,
                    "name": s.metadata.name,
                    "type": s.spec.type,
                    "cluster_ip": s.spec.cluster_ip,
                    "ports": [f"{p.port}/{p.protocol}" for p in s.spec.ports or []],
                    "selector": s.spec.selector,
                    "ready_endpoints": ready,
                }
            )
        return rows
    except Exception as e:  # noqa: BLE001
        return _err(e)


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
