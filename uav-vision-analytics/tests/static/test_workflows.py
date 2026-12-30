# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The UAV workflows are safe and agree with the Makefiles and the guides."""

import re

import pytest

from lib import repo

WORKFLOWS = sorted((repo.ROOT / ".github/workflows").glob("uav-*.yaml"))
IDS = [w.name for w in WORKFLOWS]


def _load(path):
    data = repo.load_yaml(path)
    data["on"] = data.pop(True, data.get("on"))  # YAML reads the key `on` as True
    return data


MAKE_CALL = re.compile(r"\bmake\s+(?:-C\s+(\S+)\s+)?([a-z][a-z0-9_-]*)")


def _steps(workflow):
    for name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            yield name, step


def test_the_uav_workflows_exist():
    assert {"uav-tests.yaml", "uav-live-tests.yaml"} <= set(IDS)


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_every_action_is_pinned_to_a_commit(path):
    unpinned = [step["uses"] for _, step in _steps(_load(path)) if "uses" in step and not re.search(r"@[0-9a-f]{40}$", step["uses"])]
    assert not unpinned, unpinned


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_checkouts_keep_no_credentials_and_the_token_is_read_only(path):
    workflow = _load(path)
    assert workflow["permissions"] == {"contents": "read"}
    for _, step in _steps(workflow):
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_python_is_the_version_the_pins_are_validated_on(path):
    """A runner's default python3 moves (3.14 had no wheel for a pinned dependency); the header of the requirements names the one to use."""
    versions = {step["with"]["python-version"] for _, step in _steps(_load(path)) if step.get("uses", "").startswith("actions/setup-python@")}
    header = repo.text(repo.VA / "resources/requirements.txt")
    validated = re.search(r"Python (3\.\d+)", header)
    assert validated and versions <= {validated.group(1)}, (versions, validated and validated.group(1))


def test_every_python_job_of_the_pr_workflow_sets_the_python_up():
    workflow = _load(repo.ROOT / ".github/workflows/uav-tests.yaml")
    for name, job in workflow["jobs"].items():
        runs_python = any("make " in step.get("run", "") or "python3" in step.get("run", "") for step in job.get("steps", []))
        sets_up = any(step.get("uses", "").startswith("actions/setup-python@") for step in job.get("steps", []))
        assert sets_up or not runs_python or name in ("changes", "gate"), f"{name} uses the runner's default python3"


def test_the_gate_waits_for_every_other_job_of_the_pr_workflow():
    jobs = _load(repo.ROOT / ".github/workflows/uav-tests.yaml")["jobs"]
    assert set(jobs["gate"]["needs"]) == set(jobs) - {"gate"}, "a job the gate does not wait for can fail without blocking the merge"


def test_the_gate_judges_each_job_it_waits_for():
    jobs = _load(repo.ROOT / ".github/workflows/uav-tests.yaml")["jobs"]
    script = next(step["run"] for step in jobs["gate"]["steps"] if "run" in step)
    for job in set(jobs["gate"]["needs"]) - {"changes"}:
        assert f"needs.{job}.result" in str(jobs["gate"]["steps"]), job
    assert "success" in script


def test_the_live_workflow_runs_only_on_the_label_or_by_hand_and_never_with_a_privileged_token():
    """`pull_request` gives a fork's code a read-only token and no secrets; `pull_request_target` or `push` would not."""
    workflow = _load(repo.ROOT / ".github/workflows/uav-live-tests.yaml")
    assert set(workflow["on"]) == {"pull_request", "workflow_dispatch"}, workflow["on"]
    condition = " ".join(workflow["jobs"]["live"]["if"].split())
    assert "'run-live-tests'" in condition, "a pull request must carry the run-live-tests label to start the live tests"
    assert "dependabot" in condition


def test_the_live_workflow_is_not_a_required_check_and_is_documented():
    readme = repo.text(repo.VA / "tests/README.md")
    assert "run-live-tests" in readme
    pr_jobs = _load(repo.ROOT / ".github/workflows/uav-tests.yaml")["jobs"]
    assert "live" not in pr_jobs


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_the_make_targets_a_workflow_runs_exist(path):
    targets = {
        "tests": repo.makefile_targets(repo.VA / "tests/Makefile"),
        "va": repo.makefile_targets(repo.VA / "Makefile"),
        "gs": repo.makefile_targets(repo.GS / "Makefile"),
        "root": repo.makefile_targets(repo.ROOT / "Makefile"),
    }
    missing, calls = [], 0
    for _, step in _steps(_load(path)):
        folder = step.get("working-directory", "")
        for command in MAKE_CALL.findall(step.get("run", "")):
            calls += 1
            where = command[0] or folder
            key = {"uav-vision-analytics/tests": "tests", "uav-vision-analytics": "va", "uav-ground-station": "gs"}.get(where, "root")
            if command[1] not in targets[key]:
                missing.append(f"{key}: make {command[1]}")
    assert calls, "no `make` call found: the extraction broke"
    assert not missing, missing


def test_no_workflow_names_a_device_or_selects_tests_by_one():
    """The runner decides: `make init` detects the devices and the tests skip what the host lacks, so a larger runner needs no change."""
    for path in WORKFLOWS:
        text = repo.text(path)
        assert not re.search(r"DET_DEVICE_CHOICE|needs_gpu|needs_npu|-m \"not", text), path.name


def test_the_no_gpu_override_drops_only_the_metrics_manager_device_mapping():
    lines = [line.strip() for line in repo.text(repo.VA / "tests/e2e/docker-compose-no-gpu.yml").splitlines()]
    body = [line for line in lines if line and not line.startswith("#")]
    assert body == ["services:", "metrics-manager:", "devices: !reset []"]
    for name in ("docker-compose-pymavlink.yml", "docker-compose-uavsdk.yml"):
        service = repo.compose_services(repo.VA / name)["metrics-manager"]
        assert service.get("privileged") is True, "the mapping is only redundant for a privileged container"
