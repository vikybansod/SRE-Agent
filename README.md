# SRE Agent

CLI-first SRE agent for Kubernetes. An OpenAI model, driven by the **OpenAI Agents SDK**, calls a **read-only Kubernetes MCP server** to investigate your cluster and explain what is wrong. No UI for now.

```
sre-agent (Typer CLI) -> agent core (OpenAI Agents SDK) -> MCP client (stdio) -> k8s MCP server -> Kubernetes API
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
uv run sre-agent ask "Can you check status of pods in llm namespace?"
uv run sre-agent tools               # list the MCP tools
uv run sre-agent serve-mcp           # run only the MCP server (MCP Inspector, other MCP clients)
```

Uses your current kubeconfig context (`KUBE_CONTEXT` to override). The answer goes to stdout. Tool calls are printed to stderr after the run finishes, so you can hide them with `2>$null`. The model comes from `SRE_AGENT_MODEL`, not a command-line flag.

OpenAI platform tracing is switched off in the agent, so pod names and logs are not uploaded to the OpenAI dashboard. If the Langfuse keys are set, traces go to your Langfuse instead (install `langfuse` and `openinference-instrumentation-openai-agents`; see `uv add` in the Langfuse section). Each `ask` is one trace named `sre-agent ask`, tagged `sre-agent` and `model:<name>`, with your question as the trace input and the final answer as its output.

Inspect the MCP server on its own with the MCP Inspector:

```powershell
uv run mcp dev src/sre_agent/mcp_server/server.py
```

## MCP tools (read-only)

`get_cluster_info`, `list_namespaces`, `list_nodes`, `list_pods`, `find_unhealthy_pods`, `get_pod_details`, `get_pod_logs`, `get_events`, `list_deployments`, `list_services`.

Secrets and env var values are never returned; log output is capped.

## Project layout

```
src/sre_agent/
  cli.py          Typer commands: ask, tools, serve-mcp (thin layer)
  agent.py        agent core on the OpenAI Agents SDK: ask(), list_tools()
  config.py       settings from the environment and .env
  prompts.py      system prompt
  tracing.py      optional Langfuse tracing (on when the Langfuse keys are set)
  mcp_server/     read-only Kubernetes MCP server (server.py, __main__.py)
  examples/       hand-written agent loop, kept for reference
deploy/helm/sre-agent/   Helm chart
Dockerfile
```

The agent core has no printing or argument parsing, so an API or UI can call it later.

## Docker

```powershell
uv lock                                  # creates or refreshes uv.lock (the Dockerfile needs it; rerun after changing dependencies)
docker build -t sre-agent:0.1.0 .
```

## Deploy to Kubernetes (Helm)

```powershell
kubectl create secret generic openai --from-literal=OPENAI_API_KEY=sk-...
helm install sre-agent deploy/helm/sre-agent --set openai.existingSecret=openai
kubectl exec -it deploy/sre-agent -- sre-agent ask "Which pods are unhealthy and why?"
```

The chart creates a ServiceAccount plus a read-only ClusterRole (no secrets, no exec, no write verbs). The pod idles and you run the CLI inside it. The image `sre-agent:0.1.0` must be available to the cluster's container runtime (the chart uses `imagePullPolicy: IfNotPresent`). On Rancher Desktop, check that your container engine setting lets the cluster see locally built images, or push the image to a registry.

## Tracing with Langfuse (self-hosted, local)

Langfuse runs in the same local Kubernetes cluster (Rancher Desktop) with its bundled data stores, and you reach it with `kubectl port-forward`. These steps set up the Langfuse server. The agent sends traces to it when the keys below are set (see `src/sre_agent/tracing.py`); without them tracing stays off.

**Prerequisites**

- Kubernetes v1.28 or newer (`kubectl version`) and a recent Helm 3 (`helm version`; one guide asks for 3.17+).
- `kubectl config current-context` shows `rancher-desktop`.
- Enough VM memory and CPU in Rancher Desktop preferences. The bundled stack runs web, worker, Postgres, ClickHouse, Redis and S3-compatible storage next to your other workloads.

**1. Install cert-manager and the ClickHouse operator (once per cluster)**

The bundled ClickHouse needs both, and their CRDs must exist before Langfuse is installed. Check the commands against the [langfuse-k8s README](https://github.com/langfuse/langfuse-k8s) if versions have moved.

```powershell
helm install cert-manager oci://quay.io/jetstack/charts/cert-manager --version v1.20.2 -n cert-manager --create-namespace --set crds.enabled=true
helm install clickhouse-operator oci://ghcr.io/clickhouse/clickhouse-operator-helm --version 0.0.8 -n clickhouse-operator --create-namespace
kubectl get crd | findstr /i "certificates clickhouseclusters keeperclusters"
```

Note: the ClickHouse operator is a pre-1.0 release (0.0.8). It is only used by Langfuse's storage in this local setup.

**2. Create `values.local.yaml` with random secrets**

Run this in the project root. The file is listed in `.gitignore`; never commit it.

```powershell
function New-Bytes { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); $b }
function New-Hex { -join (New-Bytes | ForEach-Object { $_.ToString('x2') }) }
function New-B64 { [Convert]::ToBase64String((New-Bytes)) }

@"
langfuse:
  salt:
    value: "$(New-Hex)"
  encryptionKey:
    value: "$(New-Hex)"
  nextauth:
    url: http://localhost:3000
    secret:
      value: "$(New-B64)"
"@ | Set-Content values.local.yaml
```

The bundled Postgres, ClickHouse, Redis and S3 passwords are generated by the chart. `nextauth.url` must match the address you open in the browser.

**3. Install Langfuse**

Keep the release name `langfuse`; the chart expects it.

```powershell
helm repo add langfuse https://langfuse.github.io/langfuse-k8s
helm repo update
helm install langfuse langfuse/langfuse -n langfuse --create-namespace -f values.local.yaml
kubectl get pods -n langfuse -w
```

`langfuse-web` and `langfuse-worker` may restart a few times while the databases start; allow up to about 5 minutes. Pods stuck in `Pending` usually mean the Rancher Desktop VM needs more memory or CPU.

**4. Open the UI**

```powershell
kubectl get services -n langfuse
kubectl port-forward svc/langfuse-web -n langfuse 3000:3000
```

Use the service port shown by the first command if it is not 3000. Open <http://localhost:3000>, create an account, an organization and a project, then create API keys in the project settings.

**5. Install the tracing packages and store the keys in `.env`** (never in Git)

```powershell
uv add langfuse openinference-instrumentation-openai-agents
```

```
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=http://localhost:3000
```

**Upgrade and remove**

```powershell
helm repo update
helm upgrade langfuse langfuse/langfuse -n langfuse -f values.local.yaml

helm uninstall langfuse -n langfuse
kubectl delete namespace langfuse
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | none | Required for `ask` |
| `SRE_AGENT_MODEL` | `gpt-4.1` | OpenAI model |
| `SRE_AGENT_MAX_STEPS` | `10` | Max agent turns per question |
| `KUBECONFIG`, `KUBE_CONTEXT` | kubeconfig default | Cluster selection |
| `MAX_LOG_LINES` | `500` | Cap for pod log tails |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | Langfuse project API keys; tracing turns on when both and the URL are set |
| `LANGFUSE_BASE_URL` | none | Langfuse URL, e.g. `http://localhost:3000` (`LANGFUSE_HOST` is also accepted) |

## Next steps

1. Interactive `chat` command that keeps context between questions.
2. Metrics tools (node/pod usage, HPA), then Prometheus queries.
3. `diagnose_pod` tool chaining details, previous logs and events.
4. Streaming output and saved investigation reports.
5. Human-approved write actions (rollout restart, scale) behind explicit confirmation.
6. Later: API and UI on top of the same agent core.
