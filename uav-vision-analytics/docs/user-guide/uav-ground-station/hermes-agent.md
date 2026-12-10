<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Query UAV Footage with a Hermes Agent

A [Hermes](https://github.com/NousResearch/hermes-agent) agent lets an operator ask about the UAV cameras in
plain language: which cameras are online, where a described object appears, how many sightings there were, and
to keep watching for new ones. The agent reads through the Video Search and Summarization (VSS) search that the
ground station already runs. It cannot control the UAV, change the cameras or run commands.

The ground station adds only the VSS MCP server and its gateway (`make up-hermes`) and one skill. The agent
itself is set up with the same steps as the
[Virtual Security Guard](https://github.com/open-edge-platform/metro-ai-suite/tree/main/virtual-security-guard-agent)
(VSG) agent, which already integrates Hermes with VSS.

```mermaid
flowchart LR
    Operator --> Hermes
    Hermes -->|model requests| Router[Inference Router] --> OVMS[OpenVINO model server]
    Hermes -->|MCP| MCP[VSS MCP server]
    MCP --> Gateway[VSS gateway] --> VSS[VSS search in the ground station]
    VSS --> UAV[UAV host cameras]
```

## What the agent can and cannot do

VSS registers MCP tools from the features the deployment enables. The ground station enables search and turns
summarization off, because VSS cannot summarize live RTSP cameras. The agent therefore gets the search and
camera tools, and no summarize tools.

| It can | It cannot |
|---|---|
| List the live cameras and their VSS state | Describe or summarize what a camera saw: the scene captions live in the dashboard's [Flight Summary](./get-started.md#flight-summary), not in VSS |
| Search indexed footage by a text description, and count sightings | Report whether a camera produces captions |
| Show the matched frame, and watch live for new sightings | Add, change or remove cameras |

## Relation to the Virtual Security Guard

| Reused from VSG | Not reused |
|---|---|
| Installing Hermes and the model server with the Agent Harness Installer (AHI), the model choice, proxy settings, limiting the tools, and starting the gateway | The VSG console and the Argus skills: they are built for building CCTV and floorplans |
| | VSG's own VSS deployment (`source setup.sh --search`): the ground station already runs VSS, and a second one would not hold the UAV streams the ground station registers |

Do not install the VSG skills on the same Hermes host without keeping them apart: VSG expects the VSS MCP server
to be the only MCP entry and replaces the other skills.

## 1. Start the MCP server

From `uav-ground-station`:

```bash
make up-hermes DEVICE=CPU
```

`up-hermes` runs `up-vss` and adds VSS's gateway and MCP server. The command prints the endpoint,
`http://<VIZ_HOST_IP>:12345/mcp` (`VSS_MCP_GATEWAY_PORT` changes the port). It has no authentication: keep
`VIZ_HOST_IP` on a trusted network. `DEVICE` only selects where VSS runs its embedding and detection models; it
does not affect the Hermes model. Connect the UAV in the dashboard so its cameras are registered in VSS.

`VIZ_HOST_IP` must be a non-loopback address of this host: the MCP server reaches VSS through it, and with
`127.0.0.1` it connects to itself. `make init` picks it with `ip route get 1.1.1.1`, then `hostname -I`. Without a
DHCP server or default route, set `VIZ_HOST_IP` and `VIZ_PUBLIC_HOST` in `.env` to a static address on the
interface that the UAV and the operators use.

## 2. Install Hermes and serve the model

Run [steps 1 and 3 of the VSG prerequisite guide](https://github.com/open-edge-platform/metro-ai-suite/blob/main/virtual-security-guard-agent/docs/user-guide/get-started/set-up-prerequisite-stack.md#3-install-the-hermes-agent-server-and-openvino-model-server)
on the Hermes host, using the model from [Choose the model](#choose-the-model). Skip VSG's VSS deployment
(its step 2) and its console: the ground station provides VSS. Use a different host from the UAV Vision
Analytics stack: the model competes with the scene captioner for memory and the integrated GPU.

The installer does not point Hermes at the model. Set it, using the served name without the `OpenVINO/` prefix,
and check the installation:

```bash
hermes config set model.provider custom
hermes config set model.base_url http://<hermes-host-ip>:8010/v1
hermes config set model.default <served-model-name>
./install.sh status
```

Behind a proxy, put the Hermes host and the ground-station host in `NO_PROXY` and `no_proxy` before you run the
installer; otherwise requests to the model and the MCP server go through the proxy and fail with
`403 Access Denied`.

## 3. Register the MCP server and install the skill

From the AHI directory, register VSS, then install the skill and keep the agent from changing the cameras the
ground station manages (it registers and reconciles them in VSS):

```bash
./install.sh mcp register vss http://<ground-station-host>:12345/mcp hermes

mkdir -p ~/.hermes/skills/uav && rm -rf ~/.hermes/skills/uav/uav-mission-footage
cp -r <path-to>/uav-ground-station/hermes-skills/uav-mission-footage ~/.hermes/skills/uav/
hermes config set mcp_servers.vss.tools.exclude '[vss_add_stream, vss_update_stream, vss_remove_stream, vss_index_video]'
hermes gateway restart
```

Restart the gateway after every change to the MCP servers or the skill: `hermes chat` runs through the Hermes
gateway, which keeps its own MCP connections and can keep a stale view of them (the symptom is
`... is not a known tool name`).

Hermes loads every skill under `~/.hermes/skills`, including the bundled ones, and they compete for the model's
attention. Move the bundled ones aside, or run the agent with `-s uav-mission-footage` as below.

## 4. Verify and use

```bash
hermes mcp list                  # vss shows "-4 excluded"
hermes mcp test vss              # lists the search and stream tools, and no summarize tools
hermes skills list               # lists uav-mission-footage
hermes chat -s uav-mission-footage -t skills,vss --reasoning none -q "which cameras are online?"
```

Example questions: "Find a white van on the front camera between 14:00 and 15:00" (VSS indexes by ingest
time), "How many people were seen on the front camera in the last 15 minutes?" (a number of sightings, not of
distinct people), "Keep watching for that van", "Stop watching".

- `-t skills,vss` enables only the skills and the VSS tools. By default Hermes sends 18 tool definitions (about
  8,000 tokens) with every model call; this list sends 6 (about 1,200 tokens) and removes the shell, file and
  browser tools. Keep `vss` in the list: `-t skills` alone leaves no way to call an MCP tool. For any other entry
  point, turn the unused toolsets off with `hermes tools` (step 6 of the VSG guide).
- `--reasoning none` skips the model's thinking tokens, which shortens every answer. A small model can be less
  reliable without them.

## Choose the model

The agent must call tools with valid arguments and read the results correctly.

| Host | Model | Notes |
|---|---|---|
| 64 GB RAM, integrated or discrete GPU | `OpenVINO/Qwen3.6-35B-A3B-int4-ov` | The model the VSG guide recommends: a mixture-of-experts model with about 3 billion active parameters, quick and reliable at tool calling. VSG validates it on a Core™ Ultra Series 3 host with 64 GB. |
| About 16 to 32 GB RAM | `OpenVINO/Qwen3.5-4B-int4-ov` (about 3.6 GB) | Runs the procedures in this guide. It more often passes wrong arguments or malforms a tool call, so use it to evaluate. |
| Any | A remote OpenAI-compatible endpoint | `hermes config set model.base_url <url>`; the host then needs no model memory. |

Hermes sends about 12,000 tokens per model call by default, and about 5,000 with `-t skills,vss`. A model served
on a CPU reads them slowly: allow minutes per answer. A GPU host is much faster.

## Offline use

Nothing here needs the internet at run time once these are staged on a connected host: the Docker images (move
them with `docker save` and `docker load`), the model exported by AHI to `~/.agent-harness-install/models`, and
the VSS embedding and detection models that VSS downloads on its first start. The installers (`nvm`, Hermes, the
model hub) need internet. With the default toolsets, a Hermes chat opened connections only to the model endpoint and
the MCP server; no connection to a public address was observed (checked with `ss`). Check the same on your host
before you rely on it.

## Stop and remove

```bash
make down-hermes                                  # ground station, VSS and the MCP server
make clean-vss-index                              # also delete the VSS index and footage
docker stop agent-harness-install-ovms agent-harness-install-ir    # pause the model server and router
```

`make down-hermes` does not stop the AHI containers: they belong to the installer and restart on boot. To remove
them and Hermes, run `./uninstall.sh --harness hermes` from the AHI directory (`--delete-models` also deletes the
model, `--keep-agent-data` keeps `~/.hermes`).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `hermes: command not found` | `export PATH="$HOME/.local/bin:$PATH"` and `source ~/.nvm/nvm.sh`. |
| `ProviderNotConfiguredError` | Set `model.provider`, `model.base_url` and `model.default` (step 2). |
| `403 Access Denied` from the provider or the MCP server | The request went through the proxy. Add the host to `NO_PROXY` and `no_proxy`, and check `model.base_url`. |
| `Provider stream returned an error event` | The model server failed: `docker logs agent-harness-install-ovms`. |
| `i915 ... context reset due to GPU hang` in `dmesg`, `CL_OUT_OF_RESOURCES` in the model server log | Long prompts hung the integrated GPU while serving `Qwen3.5-4B-int4-ov` on an Intel Core Ultra host. Serve on the CPU: set `device: "CPU"` in `~/.agent-harness-install/models/OpenVINO/<model>/graph.pbtxt` and run `docker restart agent-harness-install-ovms`. |
| `vss` shows `all` in `hermes mcp list` | The tool exclusion is missing; run the `hermes config set` command from step 3. |
| `hermes mcp test vss` fails or lists no tools | Check `make up-hermes` finished, `VIZ_HOST_IP` is not `127.0.0.1`, and the host is in `NO_PROXY`. |
| `... is not a known tool name`, or the agent says it has no VSS tool | The gateway has a stale view of the MCP servers. Run `hermes gateway restart`, and check that `hermes mcp test vss` lists the tools. |
| Answers take minutes | See [Choose the model](#choose-the-model); use `--reasoning none`, or a GPU or remote model. |
| A camera is `reconnecting` in VSS and the dashboard shows "timed out, retry" | A fault on the UAV host: see [the camera stays `reconnecting`](../uav-vision-analytics/troubleshooting.md#a-camera-stays-reconnecting-in-vss-while-its-pipeline-is-running). |
