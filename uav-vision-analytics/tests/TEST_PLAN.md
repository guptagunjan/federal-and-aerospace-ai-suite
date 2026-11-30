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
  overlay script exists, captioning publishes to MQTT with the documented parameters, DLSPS rc3 metadata contract,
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
  away, two in parallel, a used stream path ends in ERROR, DELETE by unknown id is 400 and by name does nothing,
  the rc3 metadata contract (inside accepted, five outside forms rejected), bad destination, bad JSON, unknown
  pipeline, pattern violations start nothing, missing video ends in ERROR, GPU and NPU variants, captions on
  the requested topic, caption topic outside the namespace refused.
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
- Device matrix on the stack (hardware skips), overlay on and off, caption length and prompt (heavy).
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

## Findings (tests that are red on main)

| Test | Finding |
| --- | --- |
| `static/test_compose.py::test_build_contexts_stay_inside_the_application_folder`, `skills/test_skill_rules.py::test_mavlink_router_builds_from_inside_the_application_folder` | `docker-compose-pymavlink.yml` builds `mavlink-router` from `../uav-mission-compute-sdk/...`. Removing the SDK folder breaks `make pymav-up`. |
| `static/test_pipeline_contract.py::test_model_path_patterns_do_not_let_a_request_climb_out_of_the_models_folder`, `customize/test_cust_live.py::test_a_detection_model_path_outside_the_models_folder_is_refused[..]` | The pipeline schema pattern `[A-Za-z0-9_./-]+\.xml` accepts `models/../../../etc/x.xml`; DLSPS starts the pipeline. The camera file refuses `..`, REST callers do not go through it. |
| `customize/test_cust_live.py::test_documented_rule_a_request_that_does_not_match_a_pattern_is_rejected_with_400` and the parameter tests in `live/` | modify-pipelines guide says a pattern violation is rejected with `400`; DLSPS rc3 answers `500 Unexpected error` (nothing starts). |
| `unit/gs/test_gs_summary.py::test_the_host_in_the_pdf_file_name_is_validated_like_everywhere_else`, `live/test_live_gs.py::test_a_host_that_is_not_a_hostname_or_address_is_rejected[/api/summary.pdf-*]` | `GET /api/summary.pdf` takes any `host` and puts it into the download file name; every other route validates it with `HOST_PATTERN`. |
| `unit/va/test_pipeline_manager.py::test_live_camera_npu_pipelines_are_skipped_without_an_npu_as_well` | Video NPU pipelines are skipped without an NPU, `uav_camera_npu` is started anyway. |
| `live/test_live_va_manager.py::test_a_second_start_now_does_not_break_the_running_streams` (disruptive) | A second pipeline manager (for example `make start-rtsp` twice) POSTs the same stream paths: DLSPS aborts the running pipelines and the new ones. On the GPU host this reloaded all cameras and once ended in `CL_OUT_OF_RESOURCES` and a restart of the pipeline server. |
| `customize/test_cust_scripts.py::test_the_benchmark_without_a_reachable_server_says_so` | `calc_stream_density.sh --list-pipelines` with an unreachable server exits 0 and prints nothing. |
| `static/test_hygiene.py::test_sources_carry_an_spdx_license_header` | four files lack the SPDX header. |
| `static/test_pipeline_contract.py::test_no_start_request_in_the_repository_sends_a_metadata_path_outside_resources`, `docs/test_file_refs.py::test_files_named_in_the_guide_exist[*SKILL.md]`, `skills/test_skill_files.py` | skills and their references name `/tmp` metadata paths (rejected by rc3), guide paths that do not exist (`how-to-guides/troubleshooting.md`, `view-detection-logs.md`, `vss-live-search.md`), `references/CAMERAS.md`, and `https://localhost` for an endpoint published on the host address. |
| `docs/test_file_refs.py::test_environment_variables_named_in_the_guide_are_read_by_the_code`, `::test_every_shipped_script_is_mentioned_in_a_guide` | troubleshooting names `MODEL_DOWNLOAD_EPHEMERAL_SCRIPT_URL`, which nothing reads; `scripts/mavlink_listener.py` is in no guide. |

Not tested because not possible on every machine: real camera input (`needs_camera`), NPU/GPU on hosts without them,
Gemma and other model downloads (`heavy`), the e2e script on this host (it starts and stops both stacks).
