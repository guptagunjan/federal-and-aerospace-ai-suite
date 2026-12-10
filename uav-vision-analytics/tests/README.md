<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Tests of UAV Vision Analytics and UAV Ground Station

This suite checks the standalone applications: the Vision Analytics stack (`uav-vision-analytics`) and the Ground
Station (`uav-ground-station`), their guides, customization guides and agent skills. It never edits application
files, and nothing here is shipped: the top-level `Makefile` leaves `uav-vision-analytics/tests/` out of the ZIPs.

The UAV Mission Compute SDK is not tested here, and no test depends on it. One test fails because of that
dependency on purpose: the standalone compose file still builds `mavlink-router` from the SDK folder.

## Run

```bash
cd uav-vision-analytics/tests
make test              # every change: static + docs + skills + unit (about 15 s, offline)
make test-live         # stacks running: make pymav-up here, make up (or up-vss) in the ground station
make test-customize    # customization guides (extra)
make report            # where the last report is
```

`make help` lists every target. Pass pytest options with `ARGS`, for example `make test ARGS="-k camera -x"`.
The first run creates `.venv` and installs `requirements.txt`.

| Target | What it covers | Needs |
| --- | --- | --- |
| `test` | static, docs, skills, unit | nothing (Docker only for `docker compose config`) |
| `test-static` / `-docs` / `-skills` / `-unit` | one tier | nothing |
| `test-live` | running stacks: REST, nginx, RTSP, MQTT, pipelines, manager, ground station, search | `make pymav-up`; ground station `make up` |
| `test-live-disruptive` | also starts and stops the real cameras with the pipeline manager | same, and nothing streaming |
| `test-customize` | cameras file, own video, pipelines file, scripts, detection log, device matrix | live part: the stack |
| `test-customize-heavy` | also captions (VLM models) | VLM models, GPU/NPU where asked |
| `test-e2e` | runs `e2e/validate_e2e_uav_app.sh` and reports each of its checks | Docker, Internet, models; **starts and stops both stacks** |
| `test-release` | everything above except e2e | as above |

Tests that need GPU, NPU, a camera, Docker, Internet, heavy models or permission to stop cameras skip themselves
and say why (`UAV_TESTS_HEAVY=1`, `UAV_TESTS_DISRUPTIVE=1`, `UAV_TEST_CAMERA_DEVICE=/dev/...`). Nothing is skipped
silently: the skip reason is in the report.

Where the stack is looked up for live tests: `HOST_IP` / `UAV_GS_URL` in the environment, then the `.env` files,
then Docker's port map. A different checkout than this one is tested with `UAV_SUITE_ROOT=/path/to/federal-and-aerospace-ai-suite`.

## Report

Every run writes `reports/<tiers>-<date-time>/` (and `reports/latest`):

| File | Content |
| --- | --- |
| `report.html` | totals, per-tier table, environment, every test with status, tier, duration, reason or failure text; filter by status |
| `report.md` | the same, short, for a pull request or a chat |
| `report.json` | every test as a record, for tools |
| `junit.xml` | for CI |

The environment block names the tree under test, commit, command, capabilities (GPU, NPU, camera, Docker) and
the DL Streamer Pipeline Server image. `--no-report` turns it off, `--report-dir DIR` chooses the folder.

## Layout

| Folder | Tier | Answers |
| --- | --- | --- |
| `static/` | files only | Do compose files, ports, nginx, pipelines, Makefiles and tags agree with each other and with DLSPS rc3? |
| `docs/` | guides against code | Do links, make targets, file names, snippets, REST examples, ports and tags in the guides exist and work? |
| `skills/` | agent skills | Do skills, their evals and the skills-validation script say what the code does? |
| `unit/va`, `unit/gs` | code with fakes | Camera file parser, request builder, pipeline manager, overlay; ground-station backend (fake pipeline server and relay) |
| `live/` | running stacks | Does the deployed application work, and reject bad input? |
| `customize/` | guides, extra | Do the documented customizations produce working requests and results? |
| `e2e/` | the validation script | Does a fresh deployment pass `validate_e2e_uav_app.sh`? |
| `lib/` | helpers | repo paths, loaders, fake servers, stack client, report plugin |

Test files have unique names (no `__init__.py`), so a failing id points at one file.

[TEST_PLAN.md](TEST_PLAN.md) has the plan: which tier runs when, the scenario catalog and the known findings.
