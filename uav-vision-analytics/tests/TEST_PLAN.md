<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Test plan: UAV Vision Analytics and UAV Ground Station (standalone)

## Scope

In: the Vision Analytics stack (nginx, DLSPS, pipeline manager, broker, PX4, mavlink-router, metrics), the camera
file and its parser, the pipelines, the telemetry overlay, the Ground Station (backend, relay, natural-language search,
summary), the user guides, all how-to-customize guides, and the agent skills.

Out: the UAV Mission Compute SDK and the SDK deployment mode (to be removed; no test depends on it), other
applications in the repository, the DLSPS image itself.

Principles: positive and negative cases for every input; a finding stays red (no `xfail`) until fixed; the suite
never edits application files; live tests only use stream paths `uav-test-*` and delete what they start; anything
heavy, disruptive or hardware-bound is opt-in and says why it skipped.

## Structure and when each tier runs

| Tier | Folder | Tests | Runs on | Time |
| --- | --- | --- | --- | --- |
| static | `static/` | 343 | every change | seconds |
| docs | `docs/` | 455 | every change | seconds |
| skills | `skills/` | 109 | every change | seconds |
| unit | `unit/` | 622 | every change | seconds |
| live | `live/` | 137 | a deployed stack: before a release, after a change to compose, nginx, pipelines, manager or backend | about 30 s; with `UAV_TESTS_DISRUPTIVE=1` about 2 min |
| customize | `customize/` | 199 | extra: after a change to a guide, the camera file, scripts or pipelines | about 40 s; heavy adds captions |
| e2e | `e2e/` | 16 | release candidate, fresh machine | model export, image pulls and stack starts: long |

Which tiers a change needs:

| Change | Run |
| --- | --- |
| any file | `make test` |
| a guide or skill | `make test` (docs, skills) |
| `docker-compose-*.yml`, `configs/nginx`, `.env.example`, `Makefile` | `make test`, then `make test-live` |
| `scripts/camera_config.py`, `cameras-pymavlink.yaml`, `config-*.json` | `make test`, `make test-live`, `make test-customize` |
| `scripts/mavlink_pipeline_manager.py` | `make test`, `make test-live-disruptive` |
| `gvapython/telemetry-overlay-pymavlink.py` | `make test`, `make test-live` |
| `uav-ground-station/backend` or compose | `make test`, `make test-live` |
| a new DLSPS image tag | `make test-release` |
| a release candidate | `make test-release`, then `make test-e2e` on a clean host |

Customization tests are extra on purpose: they take longer, start pipelines and need the stack for their live part.

## Scenario catalog

### static (files only)

- Hygiene and layout: required files, scripts executable and parsing, Python compiles, YAML and JSON parse, SPDX
  headers, no secrets in sources, `.env.example` holds no credentials, generated files are git-ignored and untracked.
- Compose: services, ports bound to an address and unique per stack, images pinned, `expose` unused, bind-mount
  sources and build contexts exist and stay inside the application folder, every `${VAR}` has a default or an
  `.env.example` entry and no orphan entries, `docker compose config` valid, `no_proxy` never starts with a comma.
- Cross-component: the ground station recognises every pipeline and default camera, caption topic limits agree,
  ports nginx publishes are the ones the ground station defaults, QGroundControl UDP, one DLSPS / metrics / VSS tag
  everywhere (compose, `.env.example`, guides) in one release line.
- nginx and MQTT: HTTP to HTTPS, modern TLS, security headers, routes the guides use, RTSP and MQTT passthrough,
  upstreams equal the compose ports, anonymous listener, mavlink-router endpoints, PX4 airframe hook.
- Pipelines: unique names following the naming scheme, entry shape, placeholders and parameters agree, every
  parameter validated, device in the name equals the device in the string, source element matches the deployment,
  overlay script exists, captioning publishes to MQTT with the documented parameters, every parameter reaches the string (inline or as an element property), defaults fit the schema, the video leaves through the `appsink`,
  the caption branch is throttled, schema patterns equal the parser's patterns, model-path patterns reject `..`,
  every device combination has a pipeline.
- Makefiles: documented targets exist and are listed by `help`, dry runs of VA and GS targets, `start-rtsp`,
  `check-cameras`, `cameras-status`, `pymav-up` (builds only when images are missing, never forces a pull),
  `make init` writes every variable the compose files need.

### docs

- Every relative link and anchor; every index page lists its guides; no orphan page.
- Every file, make target, environment variable, port and image tag named in a guide exists in the code.
- Every shell, JSON and YAML snippet parses; every REST example uses a real route, method and parameter;
  `curl` examples use the published address and no proxy.

### skills

- Front matter, referenced files, evals, example prompts; no `localhost` for the published endpoint.
- Rules in a skill equal the code: camera id, prompt, model path and video patterns, the VLM never on the NPU, one
  source per camera, MinIO length rules, VSS score ranges, `0` disables a filter, device lists.
- Evals check against the compose file, pipelines, manager and overlay (services, published ports, instance-id
  delete, ARM re-read, self-contained build context, pinned ultralytics).
- `validate_e2e_uav_app.sh`: valid bash, executable, every make target, container, variable, route, payload, pipeline
  name and flag it uses exists; it is what `e2e/` runs.

### unit

- Camera file: schema, every field, boundaries, unknown keys, duplicates, one source, live-camera settings, the shipped
  files; request builder for every device × captioning × source combination; CLI (`check`, `schema`, exit codes).
- Pipeline manager: start order, readiness wait, retry then give up, rejected request, unreachable server, NPU skip,
  stop, ARM and DISARM from MAVLink and MQTT, heartbeats of other systems ignored, broken edit keeps the working
  configuration, `--status` and `--start-now`.
- Overlay: telemetry parsing, text lines, missing data, region drawing.
- `make init` and scripts.
- Ground Station: camera discovery, relay path create/patch/status, sessions, caption log, UAV naming, summary and PDF,
  VSS search filtering and scoring, live sync, UI settings, Makefile targets (device and credential checks).

### live (deployed stack)

- Stack: containers up and healthy, no restart loop, 301 to HTTPS, TLS 1.2+ only, security headers, only nginx and
  mavlink-router publish ports, DLSPS and broker unreachable directly, registered pipelines and schemas equal the
  config, MQTT round trip through nginx, unknown RTSP path.
- Pipelines: start returns a 32-hex id, RUNNING with frames, request echoed, H.264 on 8555, stop and stream goes
  away, two in parallel, a second publisher on a used stream path is refused and the first keeps running, DELETE by
  unknown id is 400 and by name does nothing, keyframe interval and bitrate of the stream, overlay on and off, the
  detection log written by a `destination.metadata` file (replaces the baked `/dev/null`), a stream path that could add elements is refused, bad JSON, unknown pipeline, missing video ends in ERROR, GPU and NPU
  variants, captions on the requested topic, one message per caption.
- Manager (disruptive): `--start-now` runs every enabled camera with the pipeline and parameters the file selects,
  `--status` shows no mismatch, a second start leaves the streams alone, SIGTERM stops the cameras, a bad `--config`
  fails cleanly.
- Ground Station: dashboard and assets served, source and secret files not served, runtime config, sessions,
  detect-pipelines (reachable, unreachable, missing host), host and camera input validation on every route,
  pipeline info, relay path (idempotent, one path per host), caption-topic namespace, SSE metrics, PDF summary,
  search status, sources, live sync, search input checks, playback path traversal, missing frame.

### customize (extra)

- Cameras file: every device choice gives a request the registered pipeline accepts; caption length and prompt limits;
  names, stream paths, topics; own detection model path rules (inside `models/`, `.xml`, no `..`); own video kinds;
  one source; live-camera device nodes; RTSP source and `{uav_id}`; overlay switch; disabled camera; instance sharing.
- Own video: `convert_video.sh` output codec, container, size, rate, frame count, keyframes, loop point, naming,
  `--force`, every wrong option; the file runs as a camera source in the container.
- Pipelines file (on copies): change a property, add a parameter, add a pipeline, a missing pipeline is named by
  `check-cameras`, names outside the convention are not selectable, the guide's parameter tables equal the file.
- Detection log: JSON lines written below `resources/`, copied out with `docker cp`, telemetry lines have
  confidence 0, several writers on one file.
- Device matrix on the stack (a device the host lacks is skipped, with the reason), overlay on and off, caption length and prompt (heavy).
- Benchmark script: help, every option of the guide exists, bad values refused.

### e2e

`e2e/validate_e2e_uav_app.sh` is the skills-validation script: models, stack up, nginx to DLSPS, registered
pipelines, camera file check, one pipeline through REST + RTSP + MQTT, the pipeline manager, ground station (and
VSS) up, relay path, camera discovery, clean teardown. It writes each PASS/WARN/FAIL line to `E2E_RESULT_FILE`;
`e2e/test_e2e_validation.py` runs it once and gives one report row per check, a failed run lists the last log lines.
It edits only the ground station `.env` (`VIZ_COMPANION_HOST`, and with VSS the device variables, as the guide does) and runs the applications' own make targets. Choices
come from `DET_DEVICE_CHOICE`, `CAPTIONING_CHOICE`, `GROUND_STATION_CHOICE`, `GS_VSS_DEVICE_CHOICE`, `E2E_KEEP_STACK`.

## Report

Each run writes `report.html`, `report.md`, `report.json` and `junit.xml` (see [README.md](README.md)): per test its
status (passed, failed, error, skipped with the reason), tier, duration, markers, first line of the test's
docstring and the failure text; per tier a summary; the environment (tree, commit, command, GPU/NPU/Docker, image).

## Findings

Measured on the DLSPS 2.0 image with the fixes for the 1.0 -> 2.0 gaps (`ubuntu24-dlsps-2.0:3af53c80843c8d243e137b5d7fe9ec884c70a7f3`)
with the application migrated to it. With the stacks up and `UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1`, the live and customization
tiers pass.

No test is red or marked `xfail`. Behaviours of the pipeline server that the application works around: the RTSP push goes to an
external server (the `mediamtx` sidecar; there is no embedded RTSP server), the start reply is `{"instance_id": ...}`, the
`gvapython` MQTT helper of the 1.0 image is missing (captions use `gvametapublish` with `mqtt_address`), the MQTT client ignores
`no_proxy` (the pipeline server starts without proxy variables), and request values are not checked against the schema, so
`camera_config.py` is the only check; `unit/va/test_camera_config_fuzz.py` shows nothing unsafe passes it. REST on port 443 has
no authentication.

Known and left alone: the stream-density benchmark exits 0 without a message when the server does not answer; a live-camera pipeline (`uav_camera_npu*`) is not
skipped on a host without an NPU; the first caption after a rebuild can take longer than the e2e script waits (a cold model cache), which it reports as a WARN.

Not tested because not possible on every machine: real camera input (`needs_camera`), NPU/GPU on hosts without them, Gemma and other model
downloads (`heavy`), the e2e script on this host (it starts and stops both stacks), the UAV Mission Compute SDK stack (to be removed).
