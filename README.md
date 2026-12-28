# SRE Agent

CLI-first SRE agent for Kubernetes. An OpenAI model calls a **read-only Kubernetes MCP server** to investigate your cluster and explain what is wrong. No UI for now.

```
sre-agent (Typer CLI) -> OpenAI tool-calling loop -> MCP client (stdio) -> k8s MCP server -> Kubernetes API
```

## Setup (Python 3.14 + uv)

```powershell
uv sync
copy .env.example .env      # then set OPENAI_API_KEY
uv run sre-agent tools      # lists MCP tools; needs a kubeconfig, no OpenAI key
```

## Use

```powershell
uv run sre-agent ask "Which pods are unhealthy and why?"
uv run sre-agent ask "Why is payment-service restarting in namespace prod?" --model gpt-4.1
uv run sre-agent chat                # interactive, keeps context
uv run sre-agent serve-mcp           # run only the MCP server (MCP Inspector, Claude Desktop)
```

Uses your current kubeconfig context (`KUBE_CONTEXT` to override). Tool calls are traced to stderr; use `--quiet` to hide them.

## MCP tools (read-only)

`get_cluster_info`, `list_namespaces`, `list_nodes`, `list_pods`, `find_unhealthy_pods`, `get_pod_details`, `get_pod_logs`, `get_events`, `list_deployments`, `list_services`.

Secrets and env var values are never returned; log output is capped.

## Docker

```powershell
uv lock                                  # once, creates uv.lock (the Dockerfile needs it)
docker build -t sre-agent:0.1.0 .
```

## Deploy to Kubernetes (Helm)

```powershell
kubectl create secret generic openai --from-literal=OPENAI_API_KEY=sk-...
helm install sre-agent deploy/helm/sre-agent --set openai.existingSecret=openai
kubectl exec -it deploy/sre-agent -- sre-agent chat
```

The chart creates a ServiceAccount plus a read-only ClusterRole (no secrets, no exec, no write verbs). The pod idles and you run the CLI inside it.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | none | Required for `ask` and `chat` |
| `SRE_AGENT_MODEL` | `gpt-4.1` | OpenAI model |
| `SRE_AGENT_MAX_STEPS` | `12` | Max tool-calling rounds per question |
| `KUBECONFIG`, `KUBE_CONTEXT` | kubeconfig default | Cluster selection |
| `MAX_LOG_LINES` | `500` | Cap for pod log tails |

## Next steps

1. Metrics tools (node/pod usage, HPA), then Prometheus queries.
2. `diagnose_pod` tool chaining details, previous logs and events.
3. Streaming output and saved investigation reports.
4. Human-approved write actions (rollout restart, scale) behind explicit confirmation.
5. Later: API and UI on top of the same agent core.
