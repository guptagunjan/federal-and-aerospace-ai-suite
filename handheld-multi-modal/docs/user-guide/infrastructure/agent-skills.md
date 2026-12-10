# Infrastructure AI Agent Integration

The Open Edge Platform Infrastructure software ships with a set of agent skills that let you
run platform workflows through natural language, using GitHub Copilot or Claude Code. Instead
of manually running scripts and commands, describe the outcome you want and the agent takes
care of the rest.

Some skills are meant to run from the `edge-node-infrastructure-blueprint` folder, while others are meant to run directly in the `image-composer-tool`.

## Available Skills

| Skill | What it does | Repository |
| --- | --- | --- |
| `image-composer-build` | Builds a host OS image using the Image Composer Tool or ISO based curation | image-composer-tool |
| `image-composer-custom` | Create custom disk image templates by extending canonical base templates with additional packages, repositories, and metadata — without touching the original image-templates/ directory | image-composer-tool |
| `image-composer-list-os` | Create custom disk image templates by extending canonical base templates with additional packages, repositories, and metadata — without touching the original image-templates/ directory | image-composer-tool |
| `validate-platform-config` | Validates a provisioned edge node — checks k3s pod health, binary paths, cloud-init state, network/proxy settings, and device readiness (GPU VFs, NPU) | edge-node-infrastructure-blueprint |
| `update-install-packages` | Updates Ubuntu package configuration and installs required packages on a provisioned system | edge-node-infrastructure-blueprint |
| `set-power-profile` | Sets the platform power envelope — a named profile (LowPower 10 W, BalancedLow 15 W, BalancedHigh 20 W, Performance 25 W, MaxPerformance) or a custom PkgWatt (PL1) / SysWatt (psys) envelope with burst ratio and time window | edge-node-infrastructure-blueprint |
| `set-thermal-profile` | Sets the thermald thermal escalation policy — generates, validates, applies, and verifies staged Fan/Processor/powerclamp trip points (cool, warm, hot, thermal-max, or custom) | edge-node-infrastructure-blueprint |
| `monitor-power-thermal` | Monitors package temperature and RAPL power domains and logs results (`pt_mon.txt`) | edge-node-infrastructure-blueprint |
| `generate-platform-stress` | Generates configurable CPU and integrated-GPU load with stress-ng — control worker count, per-CPU load percentage, GPU worker count, and duration | edge-node-infrastructure-blueprint |
| `generate-openvino-stress` | Generates sustained AI inference load on CPU, GPU, or NPU using OpenVINO™ `benchmark_app` in a K3s pod or Docker container for realistic power/thermal qualification | edge-node-infrastructure-blueprint |
| `combined-power-thermal-profiling` | Orchestrates a full profiling session — chains set-power-profile → set-thermal-profile → monitor-power-thermal → generate-platform-stress and emits one consolidated enclosure report with a throttle/headroom verdict | edge-node-infrastructure-blueprint |

## How to Use Skills

Open GitHub Copilot Chat or Claude Code in the repository workspace and describe what you want in natural language. The agent matches your request to the appropriate skill, asks for any missing inputs, then runs the workflow. These skills have been verified from a developer system and, where applicable, against a provisioned target system.

For skills marked as **image-composer-tool**, run the agent CLI directly on the machine after installing and authenticating it. The repository skill scripts are available at `.github/skills` folder of the repository. Clone `main` branch of repository if repository is not present.

For skills marked as **edge-node-infrastructure-blueprint**, run the agent CLI directly on the machine after installing and authenticating it. The repository skill scripts are available at `skills` folder of the repository. Clone `main` branch of repository if repository is not present.

Quick setup example (GitHub Copilot CLI on target host):

```bash
curl -fsSL https://gh.io/copilot-install | sudo bash
copilot --version
# Login with github credentials
copilot
# then run /login
```

### Example Prompts

```text
Build an OS image for my Intel Core Ultra system. Use Ubuntu24 for handheld with Docker template.
```

```text
Create a bootable USB artifact using the ICT image at /path/to/image.iso.
```

```text
Validate this provisioned node — check pods, drivers, proxy settings, and GPU VFs.
```

```text
Add sysbench and stress-ng to ict-template only for a debug image variant.
```

### What the Agent Does

For every skill invocation the agent follows this fixed sequence:

1. **Collects required inputs** — prompts for anything not provided in the request
2. **Runs preconditions** — verifies the environment is ready before making any changes
3. **Executes steps** — runs the workflow, pausing for confirmation before any privileged or destructive action
4. **Validates results** — confirms the expected artifacts or system state are present
5. **Reports outcome** — returns artifact paths, validation status, and troubleshooting notes on failure

> [!NOTE]
> The agent will never proceed past a failed precondition or skip the validation step.
