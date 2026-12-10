# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LO-01..: the application can be deployed and run without Internet access.

The machine must already hold what a deployment needs: container images (including the two images built locally),
models and videos, certificates. These tests check that, and that a deployment asks nothing of a registry:
no pull, no build. A pipeline also runs in a container that has no network at all.
"""
import re
import subprocess

import pytest

from lib import repo, stack

pytestmark = [pytest.mark.needs_docker]
VA_COMPOSE = repo.VA / "docker-compose-pymavlink.yml"
GS_COMPOSES = [repo.GS / "docker-compose.yml", repo.GS / "docker-compose-mediamtx.yml"]
GS_VSS = repo.GS / "docker-compose-vss.yml"


def env_for(component):
    values = repo.env_keys(component / ".env.example")
    if (component / ".env").is_file():
        values.update(repo.env_keys(component / ".env"))
    return values


def images_of(compose, component, only=None):
    env = env_for(component)
    found = {}
    for name, spec in repo.compose_services(compose).items():
        if only and name not in only:
            continue
        image = spec.get("image")
        if image:
            found[name] = repo.expand(image, env)
    return found


def present(image):
    return stack.docker("image", "inspect", "-f", "{{.Id}}", image).returncode == 0


def test_every_image_of_the_vision_analytics_stack_is_on_the_machine():
    missing = {n: i for n, i in images_of(VA_COMPOSE, repo.VA).items() if not present(i)}
    assert not missing, f"not on the machine (a deployment would pull or build them): {missing}"


def test_every_image_of_the_ground_station_is_on_the_machine():
    missing = {}
    for compose in GS_COMPOSES:
        missing.update({n: i for n, i in images_of(compose, repo.GS).items() if not present(i)})
    assert not missing, missing


def test_the_vss_images_are_on_the_machine_when_a_vss_container_exists():
    running = stack.docker("ps", "-a", "--format", "{{.Names}}").stdout.split()
    if not any(n.startswith("uav-gs-vss") for n in running):
        pytest.skip("the video search stack is not deployed")
    missing = {n: i for n, i in images_of(GS_VSS, repo.GS).items() if not present(i)}
    assert not missing, missing


def test_the_two_locally_built_images_are_present_because_building_needs_the_network():
    """pip (pymavlink) and git/apt (mavlink-router) are reached while building."""
    images = images_of(VA_COMPOSE, repo.VA, only={"dlstreamer-pipeline-server", "mavlink-router"})
    assert len(images) == 2 and all(present(i) for i in images.values()), images


def test_no_service_pulls_or_builds_on_every_start():
    for compose in (VA_COMPOSE, *GS_COMPOSES, GS_VSS):
        for name, spec in repo.compose_services(compose).items():
            assert spec.get("pull_policy") not in ("always", "build"), f"{compose.name}:{name}"


def test_a_deployment_that_may_not_pull_or_build_succeeds():
    """`docker compose up --no-build --pull never` is what make pymav-up runs once the images exist."""
    out = subprocess.run(["docker", "compose", "-f", str(VA_COMPOSE), "--dry-run", "up", "--no-build", "--pull", "never", "-d"],
                         capture_output=True, text=True, cwd=repo.VA, timeout=120)
    assert out.returncode == 0, out.stderr[-600:]


def test_make_pymav_up_never_pulls_and_builds_only_missing_images():
    text = (repo.VA / "Makefile").read_text(encoding="utf-8")
    recipe = text[text.index("pymav-up:"):text.index("pymav-down:")]
    assert "--no-build" in recipe and "--pull" not in recipe.replace("--pull never", "")


# ── data the stack needs ─────────────────────────────────────────────────────

def cameras():
    cc = __import__("lib.va", fromlist=["x"]).camera_config()
    return cc.load_config(str(repo.VA / "configs/cameras-pymavlink.yaml")).cameras


def test_the_models_the_cameras_file_names_are_on_the_machine():
    resources = repo.VA / "resources"
    missing = []
    for camera in cameras():
        if not camera.enabled:
            continue
        model = resources / "models" / camera.detection.model
        for suffix in (".xml", ".bin"):
            if not model.with_suffix(suffix).is_file():
                missing.append(str(model.with_suffix(suffix).relative_to(repo.VA)))
        if camera.captioning.enabled:
            vlm = resources / "ov_models" / camera.captioning.device / camera.captioning.model / "openvino_language_model.xml"
            if not vlm.is_file():
                missing.append(str(vlm.relative_to(repo.VA)))
    assert not missing, f"missing (make model / make vlm-model need the Internet): {sorted(set(missing))}"


def test_the_videos_the_cameras_file_names_are_on_the_machine():
    missing = [c.video for c in cameras() if c.enabled and c.video and not (repo.VA / "resources/videos" / c.video).is_file()]
    assert not missing, missing


def test_the_tls_certificate_and_key_for_nginx_exist():
    ssl_dir = repo.VA / "configs/nginx/ssl"
    assert (ssl_dir / "server.crt").is_file() and (ssl_dir / "server.key").is_file(), "make pymav-up creates them with openssl, no network"


def test_the_models_are_loaded_from_disk_and_nothing_is_downloaded_at_run_time():
    """The pipelines name local files only; no pipeline contains a URL."""
    for key in ("pymavlink", "realsense"):
        for p in __import__("lib.va", fromlist=["x"]).pipeline_config(__import__("lib.va", fromlist=["x"]).CONFIG_FILES[key]):
            urls = re.findall(r"https?://[^\s!]+", p["pipeline"])
            assert not urls, f"{p['name']} reaches {urls}"


# ── a pipeline without any network ────────────────────────────────────────────

def test_a_file_pipeline_runs_in_a_container_that_has_no_network(tmp_path):
    """Detection on the CPU in a container started with --network none: the models and the video are all it needs."""
    image = images_of(VA_COMPOSE, repo.VA, only={"dlstreamer-pipeline-server"})["dlstreamer-pipeline-server"]
    if not present(image):
        pytest.skip("image not present")
    video = "/home/pipeline-server/resources/videos/uav_sample_front.avi"
    model = "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml"
    pipeline = (f"multifilesrc location={video} num-buffers=40 ! h264parse ! decodebin3 ! queue ! videoconvert ! "
                f"gvadetect device=CPU model={model} ! fakesink")
    out = subprocess.run(["docker", "run", "--rm", "--network", "none", "-e", "no_proxy=", "-e", "http_proxy=", "-e", "https_proxy=",
                          "-v", f"{repo.VA / 'resources'}:/home/pipeline-server/resources:ro", "--entrypoint", "bash", image,
                          "-c", f"cd /home/pipeline-server/src && timeout 240 python3 core/gst_validator.py --log-level ERROR \"{pipeline}\"; echo rc=$?"],
                         capture_output=True, text=True, timeout=300)
    assert "rc=0" in out.stdout, out.stdout[-500:] + out.stderr[-300:]
