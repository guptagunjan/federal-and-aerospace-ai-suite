# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""CU-30..: customizations on the running stack: device choices, own video, overlay, detection log, caption limits.

Each test follows one guide against the real pipeline server (streams uav-test-*, cleaned up afterwards).
Captioning needs the VLM models (heavy); GPU/NPU choices are skipped on hosts without them.
"""
import itertools
import json
import shutil
import subprocess
import time

import pytest

from lib import repo, stack, va

pytestmark = pytest.mark.needs_docker
cc = va.camera_config()
_n = iter(range(10_000))


def stream():
    return f"uav-test-cu-{next(_n)}-{int(time.time()) % 100000}"


def plan_request(det, vlm=None, **camera):
    cam = {"id": "cu_test", "video": "uav_sample_front.avi", "detection": {"device": det}, **camera}
    if vlm:
        cam["captioning"] = {"enabled": True, "device": vlm, "max_new_tokens": 20}
    plan = cc.build_plan(cc.parse_config({"cameras": [cam]}), check_files=False)[0]
    request = json.loads(json.dumps(plan.request))
    request["parameters"]["rtsp_location"] = f"rtsp://mediamtx:8555/{stream()}"
    if "mqtt_topic" in request["parameters"]:
        request["parameters"]["mqtt_topic"] = "uav/caption/cu_test"
    return plan.pipeline, request


def marks(det, vlm):
    out = [getattr(pytest.mark, f"needs_{d}") for d in {det, vlm} - {None, "cpu"}]
    return out + ([pytest.mark.heavy] if vlm else [])


MATRIX = [pytest.param(d, v, marks=marks(d, v), id=f"det-{d}-vlm-{v or 'off'}") for d, v in itertools.product(("cpu", "gpu", "npu"), (None, "cpu", "gpu"))]


@pytest.mark.parametrize("det,vlm", MATRIX)
def test_the_request_the_camera_file_builds_runs_on_the_chosen_devices(cleanup_pipelines, det, vlm):
    pipeline, request = plan_request(det, vlm)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    state = cleanup_pipelines.wait_running(stack.instance_id(reply), 300 if vlm or det == "npu" else 120)
    assert state, f"{pipeline} did not reach RUNNING"
    assert state["avg_fps"] >= 0


# ── overlay ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("overlay", [True, False])
def test_the_stream_is_served_with_the_overlay_flag_on_and_off(cleanup_pipelines, host_ip, overlay):
    """overlay: false is accepted but not applied by DLSPS 2.0 for RTSP (see test_camera_config_plan): the stream is served either way."""
    pipeline, request = plan_request("cpu", overlay=overlay)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 120)
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    video = stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{request['parameters']['rtsp_location'].rsplit('/', 1)[-1]}", timeout=8), 40, 1)
    assert video and video["codec_name"] == "h264"


# ── own video ────────────────────────────────────────────────────────────────

@pytest.fixture
def own_video(tmp_path):
    """A video prepared with scripts/convert_video.sh and copied into the container's videos folder."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    name = f"uav_test_own_{int(time.time()) % 100000}.avi"
    source = tmp_path / "src.mp4"
    made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3", "-c:v", "libx264", "-y", str(source)],
                          capture_output=True, text=True, timeout=60)
    assert made.returncode == 0, made.stderr
    out = tmp_path / name
    done = subprocess.run(["bash", str(repo.VA / "scripts/convert_video.sh"), str(source), "-o", str(out), "-n", "60", "-g", "30", "-p", "ultrafast"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    target = f"/home/pipeline-server/resources/videos/{name}"
    copied = stack.docker("cp", str(out), f"{stack.DLSPS_CONTAINER}:{target}")  # lands as root: cleanup needs exec -u root
    assert copied.returncode == 0, copied.stderr
    try:
        yield name
    finally:
        stack.docker("exec", "-u", "root", stack.DLSPS_CONTAINER, "rm", "-f", target)


def test_a_converted_own_video_runs_as_a_camera_source(cleanup_pipelines, own_video):
    pipeline, request = plan_request("cpu", video=own_video)
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    instance = stack.instance_id(reply)
    assert cleanup_pipelines.wait_running(instance, 120)
    assert stack.wait_for(lambda: cleanup_pipelines.state(instance).get("frame_fps", 0) > 0, 30, 1)


def test_a_video_that_is_not_in_the_videos_folder_never_reaches_running(cleanup_pipelines):
    pipeline, request = plan_request("cpu", video="uav_test_missing.avi")
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    if reply.status_code == 200:
        end = cleanup_pipelines.wait_state(stack.instance_id(reply), {"ERROR", "ABORTED", "COMPLETED"}, 60)
        assert end and end["state"] == "ERROR", end
    else:
        assert reply.status_code >= 400


# ── detection model ──────────────────────────────────────────────────────────

def test_a_detection_model_that_does_not_exist_never_reaches_running(cleanup_pipelines):
    pipeline, request = plan_request("cpu", detection={"device": "cpu", "model": "nothing/here/model.xml"})
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    if reply.status_code == 200:
        end = cleanup_pipelines.wait_state(stack.instance_id(reply), {"RUNNING", "ERROR", "ABORTED"}, 90)
        assert end and end["state"] in ("ERROR", "ABORTED"), end
    else:
        assert reply.status_code >= 400






# ── caption limits ───────────────────────────────────────────────────────────





@pytest.mark.heavy
def test_a_custom_prompt_and_caption_length_reach_the_caption(cleanup_pipelines, host_ip):
    pipeline, request = plan_request("cpu", "cpu")
    request["parameters"]["captioner_prompt"] = "Name the main colour in the scene."
    request["parameters"]["captioner_generation_config"] = "max_new_tokens=12,num_beams=1,do_sample=false,temperature=0.1,repetition_penalty=1.1"
    request["parameters"]["mqtt_topic"] = topic = f"uav/caption/cu_{int(time.time()) % 100000}"
    reply = cleanup_pipelines.post(f"/pipelines/user_defined_pipelines/{pipeline}", request)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 300)
    message = stack.mqtt_first_message(host_ip, topic, timeout=240, accept=lambda p: stack.caption_of(p) is not None)
    assert message, "no message with a caption within 240 s"
    assert 0 < len(stack.caption_of(message[1]).split()) < 40, "a 12-token limit gave a long text"


# ── detection log (view-detection-logs guide) ────────────────────────────────

LOG = f"{stack.RESOURCES}/uav-test-cu.jsonl"


@pytest.fixture
def log_file():
    yield LOG
    stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", LOG)


def test_the_detection_log_is_written_as_json_lines_and_can_be_copied_out(cleanup_pipelines, log_file, tmp_path):
    body = stack.pipeline_body(path=stream())
    del body["parameters"]["detection_log_path"]     # the guide: use the destination or the parameter, not both (a second file-path is refused)
    body["destination"] = {"metadata": {"type": "file", "path": log_file, "format": "json-lines"}}
    reply = cleanup_pipelines.start("uav_object_detection_cpu", body)
    assert reply.status_code == 200, reply.text
    instance = stack.instance_id(reply)
    assert cleanup_pipelines.wait_running(instance, 120)
    assert stack.wait_for(lambda: stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"wc -l < {log_file}").stdout.strip().isdigit()
                          and int(stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", f"wc -l < {log_file}").stdout.strip()) >= 5, 60, 2)
    cleanup_pipelines.stop(instance)
    copied = tmp_path / "log.jsonl"
    assert stack.docker("cp", f"{stack.DLSPS_CONTAINER}:{log_file}", str(copied)).returncode == 0
    rows = [json.loads(line) for line in copied.read_text().splitlines() if line.strip()]
    assert len(rows) >= 5
    for row in rows:
        assert {"resolution", "timestamp"} <= set(row)
        assert row["resolution"]["width"] > 0
        for obj in row.get("objects", []):
            assert {"detection", "x", "y", "w", "h"} <= set(obj) and {"bounding_box", "confidence", "label"} <= set(obj["detection"])


def test_the_guide_says_the_pipeline_server_does_not_check_values():
    """DLSPS 2.0 inserts parameter values as written; the guide tells readers so."""
    guide = repo.guide("modify-pipelines.md", "uav-vision-analytics").read_text(encoding="utf-8")
    assert "does not check a value" in guide or "does not enforce it" in guide
