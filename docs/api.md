# API and MCP

The portal exposes the job statistics to external tools through two interfaces:

* the REST API at `/api/`, for scripts,
* the MCP (Model Context Protocol) endpoint at `/mcp/`, for LLM clients (such as Claude Desktop or an MCP-enabled agent).

Both interfaces authenticate with an API token.

## API tokens

Every user can create and revoke API tokens from the **API/MCP access** page of the portal (top bar entry, `/secure/api-access/`).

* A token is an opaque string. It is shown **only once**, right after it is created. Copy it immediately: the portal cannot show it again.
* After creation, the token page only shows the label, the creation date, the last use and the expiration date.
* A token gives access to the REST API and to the MCP endpoint with the same rights as the user: a regular user can only see their own jobs and the jobs of the accounts they are member of, a staff user can see the jobs of any user.
* A token created from the portal page expires 30 days after its creation (configurable with the `TOKEN_EXPIRE_DAYS` setting). Tokens created elsewhere (for example from the Django admin) do not expire. Create a new token before its expiration date: the old key is not shown again and cannot be renewed.
* To stop a client, revoke the token. The client loses access immediately.

Staff members can also list and revoke any token from the Django admin (`/admin/tokens/`).

## REST API

The REST API is documented by the browsable API at `/api/` (when browsing as a staff user). The main endpoint is the list of jobs:

    curl -H "Authorization: Token <token>" \
        "https://<portal>/api/jobs/?format=datatables&state=RUNNING"

The token is passed in the `Authorization` header with the `Token` prefix.

## MCP endpoint

The MCP endpoint speaks the MCP protocol with the Streamable HTTP transport (a single POST endpoint, JSON-RPC 2.0, no session). It is at `/mcp/`.

### Tools

* **`list_jobs`** — list the jobs of a user or of an account, with their state, times, nodes and allocated cores, memory and GPUs.
* **`job_details`** — the statistics of a job: state, times, nodes, resources, CPU/memory/GPU usage, energy cost, applications, and the same list of comments (recommendations) as the job page of the portal.
* **`job_timeseries`** — the time series of a metric of a job (the data of the graph of the job page): `cpu`, `mem`, `thread`, `lustre_mdt`, `lustre_ost`, `gpu_utilization`, `gpu_memory_utilization`, `gpu_memory`, `gpu_power`, `gpu_pcie`, `gpu_nvlink`, `ethernet_bdw`, `infiniband_bdw`, `disk_iops`, `disk_bdw`, `disk_used`, `mem_bdw`, `l2_rate`, `l3_rate`, `cpu_interconnect`, `ipc`, `power`.
* **`user_summary`** — the current usage of a user on the cluster (CPU, memory and GPU usage of the last hour, running jobs).
* **`user_timeseries`** — the time series of a metric of a user (the data of the graphs of the user page): `cpu`, `mem`, `lustre_mdt`, `lustre_ost`, `gpu_utilization`, `gpu_power`.

The `lustre_mdt` and `lustre_ost` metrics of `job_timeseries` and `user_timeseries` are only offered when the Lustre exporter is installed (`lustre_exporter` is in `EXPORTER_INSTALLED`), like the portal, which hides the Lustre graphs in that case.
* **`top_compute`** — the top users and accounts by allocated cores, with usage ratios and waste flags (the top compute page).
* **`top_gpucompute`** — the top users and accounts by allocated GPUs, with GPU utilization and waste flags (the top GPU compute page).
* **`top_largemem`** — the running jobs of the large partitions, with usage ratios and waste flags (the top large memory page).
* **`top_lustre`** — the top users of a Lustre filesystem (argument `fs`): metadata IOPS and read/write bandwidth of the last 24 hours (the top Lustre page). This tool is only exposed when the Lustre exporter is installed (`lustre_exporter` is in `EXPORTER_INSTALLED`).

A regular user can only query their own jobs and the jobs of the accounts they are member of. A staff user can query the jobs of any user. The `top_*` tools are only available to a staff user, and they are only listed to a staff user (in the `tools/list` method and on the API/MCP access page of the portal).

### Client configuration

For an MCP client that supports a static `Authorization` header (for example the `mcp-remote` wrapper, or a client with headers support), point it at the portal with the token:

```json
{
    "mcpServers": {
        "userportal": {
            "url": "https://<portal>/mcp/",
            "headers": {
                "Authorization": "Token <token>"
            }
        }
    }
}
```

A minimal manual exchange, to test the endpoint from a shell:

    # initialize
    curl -s -X POST https://<portal>/mcp/ \
        -H "Authorization: Token <token>" \
        -H "Content-Type: application/json" \
        -d '{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}'

    # list the tools
    curl -s -X POST https://<portal>/mcp/ \
        -H "Authorization: Token <token>" \
        -H "Content-Type: application/json" \
        -d '{"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}'

    # call a tool
    curl -s -X POST https://<portal>/mcp/ \
        -H "Authorization: Token <token>" \
        -H "Content-Type: application/json" \
        -d '{"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_jobs", "arguments": {"state": "RUNNING"}}}'

## Requirements

The MCP endpoint is provided by the `jobstats` module. It needs the same data as the job pages of the portal (the Slurm database and Prometheus, see the [jobstats](jobstats.md) documentation).
