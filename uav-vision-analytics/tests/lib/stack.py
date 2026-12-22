# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Helpers for tests against a running stack: REST (always without the corporate proxy), RTSP, MQTT, Docker."""
import json
import os
import re
import shutil
import subprocess
import time

import requests
import urllib3

from . import repo

urllib3.disable_warnings()

TEST_PATH_PREFIX = "uav-test-"
RESOURCES = "/home/pipeline-server/resources"
DLSPS_CONTAINER = "uav-va-dlstreamer-pipeline-server"


def run(*cmd, timeout=60, check=False):
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, check=check)


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


def docker(*args, timeout=60):
    return run("docker", *args, timeout=timeout)


def container_state(name: str):
    """(running, health) of a container; (False, None) when it does not exist."""
    if not have("docker"):
        return False, None
    result = docker("inspect", "-f", "{{.State.Running}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}", name)
    if result.returncode != 0:
        return False, None
    running, _, health = result.stdout.strip().partition("|")
    return running == "true", health or None


def docker_exec(container: str, *cmd, timeout=60, env=None):
    args = ["exec"]
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    return docker(*args, container, *cmd, timeout=timeout)


def detect_host_ip() -> str:
    """HOST_IP of the deployed VA stack: the environment, then its .env, then where nginx is published."""
    if os.environ.get("HOST_IP"):
        return os.environ["HOST_IP"]
    env_file = repo.VA / ".env"
    if env_file.is_file():
        value = repo.env_keys(env_file).get("HOST_IP")
        if value:
            return value
    if have("docker"):
        result = docker("port", "uav-va-nginx", "443")
        match = re.match(r"^([0-9.]+):443", result.stdout.strip()) if result.returncode == 0 else None
        if match and match.group(1) != "0.0.0.0":
            return match.group(1)
    return "127.0.0.1"


def wait_for(predicate, timeout: float, interval: float = 1.0):
    """Value of predicate() as soon as it is truthy, else None after timeout."""
    deadline = time.time() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.time() >= deadline:
            return None
        time.sleep(interval)


class Dlsps:
    """REST client of the DL Streamer Pipeline Server through nginx (HTTPS with a self-signed certificate)."""

    def __init__(self, host: str, port: int = 443):
        self.host = host
        self.base = f"https://{host}" + ("" if port == 443 else f":{port}")
        self.http = requests.Session()
        self.http.trust_env = False      # a proxy answers 504 for these addresses
        self.http.verify = False

    def get(self, path, timeout=30, **kw):
        return self.http.get(self.base + path, timeout=timeout, **kw)

    def post(self, path, body, timeout=300, **kw):
        return self.http.post(self.base + path, json=body, timeout=timeout, **kw)

    def delete(self, path, timeout=30):
        return self.http.delete(self.base + path, timeout=timeout)

    def healthy(self, timeout=10) -> bool:
        try:
            return self.get("/pipelines/status", timeout=timeout).status_code == 200
        except requests.RequestException:
            return False

    def pipelines(self) -> list:
        return self.get("/pipelines").json()

    def pipeline_names(self) -> set:
        return {p.get("version") or p.get("name") for p in self.pipelines()}

    def status(self) -> list:
        return self.get("/pipelines/status").json()

    def instance(self, instance_id: str) -> dict:
        return self.get(f"/pipelines/{instance_id}").json()

    def state(self, instance_id: str) -> dict:
        resp = self.get(f"/pipelines/{instance_id}/status")
        return resp.json() if resp.status_code == 200 else {}

    def start(self, pipeline: str, body: dict, timeout=300):
        return self.post(f"/pipelines/user_defined_pipelines/{pipeline}", body, timeout=timeout)

    def stop(self, instance_id: str):
        try:
            return self.delete(f"/pipelines/{instance_id}")
        except requests.RequestException:
            return None

    def wait_state(self, instance_id: str, states, timeout=180):
        def reached():
            state = self.state(instance_id)
            return state if state.get("state") in states else None
        return wait_for(reached, timeout)

    def wait_running(self, instance_id: str, timeout=180):
        """The status dict once RUNNING; None on timeout or when the pipeline ended."""
        end = time.time() + timeout
        while time.time() < end:
            state = self.state(instance_id)
            if state.get("state") == "RUNNING":
                return state
            if state.get("state") in ("ERROR", "ABORTED", "COMPLETED"):
                return None
            time.sleep(1)
        return None

    def stop_test_pipelines(self):
        """Delete every pipeline a test started (stream path starts with uav-test-)."""
        for inst in self.status():
            if inst.get("state") not in ("RUNNING", "QUEUED"):
                continue
            try:
                params = (self.instance(inst["id"]).get("request") or {}).get("parameters") or {}
            except (requests.RequestException, ValueError):
                continue
            if str(params.get("rtsp_location", "")).rsplit("/", 1)[-1].startswith(TEST_PATH_PREFIX):
                self.stop(inst["id"])


def instance_id(reply) -> str:
    """The id in a start reply: DLSPS 2.0 answers {"instance_id": "<uuid>"}, DLSPS 1.0 a bare JSON string."""
    data = reply.json()
    return data["instance_id"] if isinstance(data, dict) else data


def pipeline_body(*, path: str, video="uav_sample_front.avi", extra=None) -> dict:
    """A start request for the file-source pipelines, in the shape the pipeline manager sends.

    DLSPS 2.0 sets whole element properties and applies no schema defaults, so every parameter the pipeline needs is sent,
    with full paths; the pipeline pushes its own stream to `rtsp_location` (no destination.frame)."""
    video = video if video.startswith("/") else f"{RESOURCES}/videos/{video}"
    return {"parameters": {"video": video, "rtsp_location": f"rtsp://mediamtx:8555/{path}",
                           "detection_model": f"{RESOURCES}/models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
                           "detection_instance_id": "insttest_yolo11s", "overlay_label": ["uav-test"],
                           "overlay_displ_cfg": "thickness=6", "detection_log_path": "/dev/null", **(extra or {})}}


def caption_extra(topic: str, device="cpu", max_new_tokens=30) -> dict:
    """The extra parameters of a captioning pipeline (uav_object_detection_<det>_<cap>), as the pipeline manager sends them."""
    return {"captioner_model_path": f"{RESOURCES}/ov_models/{device}/InternVL2-1B", "captioner_instance_id": f"insttest_vlm_{device}",
            "captioner_prompt": "Describe the scene in one sentence.",
            "captioner_generation_config": f"max_new_tokens={max_new_tokens},num_beams=1,do_sample=false,temperature=0.1,repetition_penalty=1.1",
            "mqtt_topic": topic, "mqtt_address": "broker:1883"}
def rtsp_probe(url: str, timeout=15):
    """{'codec_name', 'width', 'height'} of the first video stream, or None."""
    if not have("ffprobe"):
        return None
    cmd = ["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-select_streams", "v:0",
           "-show_entries", "stream=codec_name,width,height", "-of", "json", "-timeout", str(timeout * 1_000_000), url]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5, check=False)
    except subprocess.TimeoutExpired:
        return None
    if result.returncode != 0:
        return None
    streams = json.loads(result.stdout or "{}").get("streams") or []
    return streams[0] if streams else None


def mqtt_first_message(host: str, topic: str, timeout=60, port=1883, accept=None):
    """(topic, payload bytes) of the first message on topic that `accept(payload)` approves (any message by default), or None."""
    import paho.mqtt.client as mqtt

    box = {}

    def on_message(c, u, msg):
        if "msg" not in box and (accept is None or accept(msg.payload)):
            box["msg"] = (msg.topic, msg.payload)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, u, f, rc, p=None: c.subscribe(topic)
    client.on_message = on_message
    try:
        client.connect(host, port, keepalive=30)
    except OSError:
        return None
    client.loop_start()
    try:
        return wait_for(lambda: box.get("msg"), timeout, 0.5)
    finally:
        client.loop_stop()
        client.disconnect()


def caption_of(payload: bytes):
    """The caption text of a pipeline's MQTT message: the flat `result` (the pipeline's own gvametapublish, like DLSPS 1.0), or None."""
    try:
        text = json.loads(payload)["result"]
    except (ValueError, KeyError, TypeError):
        return None
    return text if isinstance(text, str) and text else None


def tcp_open(host: str, port: int, timeout=3) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
