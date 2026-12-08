<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Hermes agent for the ground station

A Hermes agent that searches, live-tracks and summarizes UAV footage. It reuses VSS's own MCP server,
the Agent Harness Installer (AHI) and the Virtual Security Guard (VSG) Hermes setup. This folder adds one
skill; `../flight-summary-mcp/server.py` adds one tool, the existing Flight Summary.

## 1. Start the MCP servers

```bash
make up-hermes DEVICE=CPU        # dashboard + VSS search + both MCP servers
```

Connect the UAV in the dashboard. The Flight Summary only has captions from connected UAVs.

## 2. Install Hermes with AHI

Run Hermes and its model on a different host from the UAV stack, or point it at a remote OpenAI-compatible
endpoint (`hermes config set model.base_url ...`). On a single 30 GB host with one iGPU:

- A 35B model (15-19 GB) starved the UAV captioner, so captions came out without text.
- Serving the model on the iGPU wedged the captioner (i915 fence timeout); restart `uav-va-dlstreamer-pipeline-server` to recover.
- Serving it on CPU keeps captions healthy, but Hermes sends about 12k tokens per request, so the first token took about 10 minutes.

AHI is self-contained, so clone only it, not the whole `edge-ai-libraries` repository:

```bash
git clone --filter=blob:none --sparse --depth 1 --branch v2026.3.0-rc3 \
  https://github.com/open-edge-platform/edge-ai-libraries.git
git -C edge-ai-libraries sparse-checkout set frameworks/agent-harness-install
cd edge-ai-libraries/frameworks/agent-harness-install
HARNESS_ADVERTISED_HOST=<host-ip> ./install.sh --harness hermes --runtime host --model OpenVINO/Qwen3.5-9B-int8-ov
```

The two prompts are skipped by the variable and `--runtime host`. Asked by hand, press Enter at
"Runtime [host/openshell]" and give the IP only at "Host/IP to advertise". If the installer just installed
Node.js, run `source ~/.nvm/nvm.sh` or open a new terminal before the next step.
Model choice, proxy variables, `hermes config set model.*`, the API server key and
`hermes gateway start` are the same as for VSG: steps 3, 6 and 7 of
`metro-ai-suite/virtual-security-guard-agent/docs/user-guide/get-started/set-up-prerequisite-stack.md`.
Add `--runtime openshell` to sandbox the agent.

## 3. Register the MCP servers and install the skill

```bash
./install.sh mcp register vss http://<ground-station-host>:12345/mcp hermes
./install.sh mcp register uav-flight-summary http://<ground-station-host>:3003/mcp hermes
./install.sh skill install <path-to>/uav-ground-station/hermes-skills/uav-mission-footage
```

The ground station registers its own cameras in VSS, so the agent must not change them. Exclude those
tools in `~/.hermes/config.yaml` (`hermes mcp configure vss` is an interactive picker and changes nothing
unless you toggle tools in it):

```yaml
mcp_servers:
  vss:
    tools:
      exclude: [vss_add_stream, vss_update_stream, vss_remove_stream, vss_index_video]
```

`hermes mcp list` then shows `vss ... -4 excluded`. Restart the gateway after installing the skill.

## 4. Check

```bash
hermes mcp test vss
hermes mcp test uav-flight-summary
./scripts/smoke-test-hermes.sh        # rounds, memory and log check
```

Ask the agent: "which cameras are online?", "find a vehicle on the front camera", "what has the front
camera seen in the last 15 minutes?".
