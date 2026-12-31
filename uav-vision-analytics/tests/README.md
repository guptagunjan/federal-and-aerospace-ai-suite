<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# UAV applications test suite

Automated tests for UAV Vision Analytics, UAV Ground Station (with video search), their guides and agent skills. Run it
after any change — a new pipeline-server image, a pipeline or camera edit, a guide update — instead of a manual sanity
check. The suite is not shipped in the release ZIPs and never modifies application files.

## Run

```bash
cd uav-vision-analytics/tests
make test        # offline, about a minute: what every pull request runs
make test-live   # against the running stacks (starts and stops cameras)
make test-e2e    # fresh install from the ZIP (replaces both stacks)
make lint        # ruff, shellcheck, actionlint; `make fmt` fixes formatting
make help        # all targets
```

Requirements: Python 3.12, `make`, `zip`, `unzip`, `git`; Docker for `test-live` and `test-e2e`. The first run creates
`.venv/`. Pass pytest options with `ARGS`, for example `make test ARGS="-k camera -x"`.

Before `make test-live`, start the stacks: `make pymav-up` in `uav-vision-analytics/`, and `make up` (viewer only) or
`make up-vss` (viewer and video search) in `uav-ground-station/`. In `make up` mode the search routes are checked to be
off, and the search tests are skipped.

| Target | Covers |
| --- | --- |
| `make test` | static checks (compose, ports, tags, nginx, pipelines, Makefiles), guides, skills, unit tests and the release ZIP. Add `COVERAGE=1` for line coverage |
| `make test-live` | REST, RTSP, MQTT, pipeline manager, ground station and search on the running stacks, and every customization guide |
| `make test-e2e` | the first-time user journey: unzip, `make init`, `make model`, both stacks, a pipeline, the dashboard in a browser |
| `make test-all` | `make test`, then `make test-live` |
| `make test-coverage` | coverage of the applications' Python code by the unit tests (HTML in `reports/coverage/`) |

What to run for a change: guides or skills only → `make test`; code, configs, compose files or a new image tag →
`make test` and `make test-live`; a release candidate → also `make test-e2e` on a clean host.

## Settings

| Variable | Effect |
| --- | --- |
| `HOST_IP`, `UAV_GS_URL` | address of the stacks (default: the `.env` files) |
| `UAV_SUITE_ROOT` | test another tree, for example an unzipped release |
| `UAV_TEST_DEVICES` | limit the inference devices, for example `cpu,gpu` |
| `UAV_TEST_GS_MODE` | `basic` (`make up`) or `vss` (`make up-vss`): fail when the ground station runs the other mode (default: either) |
| `UAV_TEST_CAMERA_DEVICE` | live camera for the camera tests (default: first `/dev/v4l/by-id/*`) |
| `UAV_TESTS_KEEP_REPORTS` | number of report folders kept (default 20) |

A test that needs hardware the host does not have (GPU, NPU, camera, captioning model) is reported as skipped with the
reason.

## Reports

Each run writes `reports/<tiers>-<time>/` with `report.html`, `report.md`, `report.json` and `junit.xml`;
`reports/latest` points at the newest. `make report` prints its location.

## CI

- **`UAV tests`** (`.github/workflows/uav-tests.yaml`) runs on every pull request that touches the UAV apps: lint,
  `make test COVERAGE=1`, and the e2e journey on the built ZIP (skipped when only guides or skills change). Make
  **`UAV tests / gate`** the required check. Nightly, the e2e journey also runs on the published package.
- **`UAV live tests`** (`.github/workflows/uav-live-tests.yaml`) starts both stacks on the runner and runs
  `make test-live` and `make test-e2e`. Add the label **`run-live-tests`** to a pull request to run it; it runs again on
  every push while the label is on.

## Adding tests

- The folder sets the tier (`static/`, `docs/`, `skills/`, `unit/`, `package/`, `live/`, `customize/`, `e2e/`).
- Mark hardware needs with `needs_gpu`, `needs_npu`, `needs_camera`, `needs_vlm`, `needs_docker` or `needs_network`.
- The first docstring line is the test's description in the report.
- Live tests use stream paths starting with `uav-test-` and the `cleanup_pipelines` fixture. Detection logs go to
  `stack.LOG_DIR` (`resources/logs/`), the only folder the pipeline server can write.
- Write only to `tmp_path`, never into the application folders.

[TEST_PLAN.md](TEST_PLAN.md) lists what each tier covers.
