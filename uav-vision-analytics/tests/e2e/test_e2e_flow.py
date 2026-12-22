# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""E2E-20..: the whole application on the running stacks, as an operator uses it.

The camera manager starts the cameras of CAMERAS below (a fixed, moderate set: the heavy mixes are in customize/); then the RTSP streams, the captions on MQTT, the
ground station (cameras, Flight Summary with camera filter and PDF) and VSS (live sync, search, thumbnail, playback) are checked.
Disruptive (it starts and stops the cameras) and heavy (VLM): UAV_TESTS_HEAVY=1 UAV_TESTS_DISRUPTIVE=1 make test-e2e
"""
import json
import signal
import subprocess
import time

import pytest

from lib import repo, stack, va

pytestmark = [pytest.mark.heavy, pytest.mark.disruptive, pytest.mark.needs_docker, pytest.mark.timeout(1500)]
cc = va.camera_config()
MANAGER = "/home/pipeline-server/scripts/pipeline_manager.py"


PROMPT = "Describe what you see in the scene."
CAMERAS = f"""version: 1
cameras:
  - id: front_camera
    video: uav_sample_front.avi
    detection: {{device: npu, model: yolo11s/yolo11s_openvino_model/yolo11s.xml}}
    captioning: {{enabled: true, device: gpu, model: InternVL2-1B, prompt: "{PROMPT}", max_new_tokens: 40}}
  - id: bottom_camera
    video: uav_sample_bottom.avi
    overlay: false
    detection: {{device: gpu, model: yolo11s/yolo11s_openvino_model/yolo11s.xml}}
    captioning: {{enabled: false}}
  - id: back_camera
    video: uav_sample_back.avi
    detection: {{device: cpu, model: yolo11s/yolo11s_openvino_model/yolo11s.xml}}
    captioning: {{enabled: false}}
"""


def stop_managers():
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-INT", "-f", "pipeline_manager.py")
    time.sleep(5)
    stack.docker_exec(stack.DLSPS_CONTAINER, "pkill", "-f", "pipeline_manager.py")


@pytest.fixture(scope="module")
def cameras(dlsps, host_ip, tmp_path_factory):
    """The cameras of CAMERAS, started by the manager; they run for the whole module."""
    config = tmp_path_factory.mktemp("e2e") / "cameras.yaml"
    config.write_text(CAMERAS, encoding="utf-8")
    assert stack.docker("cp", str(config), f"{stack.DLSPS_CONTAINER}:/tmp/e2e-cameras.yaml").returncode == 0
    plans = cc.build_plan(cc.load_config(str(config)), check_files=False)
    npu = stack.docker_exec(stack.DLSPS_CONTAINER, "printenv", "NPU_DEVICE").stdout.strip() not in ("", "/dev/null")
    plans = [p for p in plans if npu or "_npu" not in p.pipeline]
    assert plans, "no camera can run on this host"
    stop_managers()
    for inst in dlsps.status():
        if inst.get("state") in ("RUNNING", "QUEUED"):
            dlsps.stop(inst["id"])
    time.sleep(10)
    manager = subprocess.Popen(["docker", "exec", "-e", f"HOST_IP={host_ip}", stack.DLSPS_CONTAINER, "python3", MANAGER, "--start-now", "--config", "/tmp/e2e-cameras.yaml"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        def running():
            found = {}
            for inst in dlsps.status():
                if inst.get("state") != "RUNNING":
                    continue
                params = (dlsps.instance(inst["id"]).get("request") or {}).get("parameters") or {}
                found[str(params.get("rtsp_location", "")).rsplit("/", 1)[-1]] = inst
            return found if all(p.rtsp_path in found for p in plans) else None
        assert stack.wait_for(running, 600, 5), f"not all of {[p.camera_id for p in plans]} reached RUNNING"
        yield plans
    finally:
        stop_managers()  # SIGINT to `docker exec` does not reach the process inside the container
        manager.kill()
        manager.wait(timeout=30)
        dlsps.stop_test_pipelines()
        for inst in dlsps.status():
            if inst.get("state") in ("RUNNING", "QUEUED"):
                dlsps.stop(inst["id"])


def test_every_camera_streams_1080p_h264_with_the_keyframe_interval_and_bitrate_of_the_application(cameras, host_ip):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    for plan in cameras:
        video = stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{plan.rtsp_path}", timeout=8), 60, 2)
        assert video and video["codec_name"] == "h264", plan.camera_id
    # keyframes and bitrate measured inside the server container (ffmpeg is there)
    for plan in cameras:
        script = (f"ffmpeg -v error -rtsp_transport tcp -i rtsp://mediamtx:8555/{plan.rtsp_path} -t 6 -c copy -f mpegts -y /tmp/e2e.ts && "
                  "ffprobe -v error -select_streams v:0 -show_entries packet=flags -of csv=p=0 /tmp/e2e.ts && stat -c %s /tmp/e2e.ts && rm -f /tmp/e2e.ts")
        out = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", script, timeout=90).stdout.split()
        flags, size = out[:-1], int(out[-1])
        keys = [i for i, f in enumerate(flags) if "K" in f]
        assert {b - a for a, b in zip(keys, keys[1:])} == {15}, plan.camera_id
        assert 5e6 <= size * 8 / 6 <= 14e6, f"{plan.camera_id}: {size * 8 / 6e6:.1f} Mbit/s"
        assert len(flags) >= 6 * 20, f"{plan.camera_id}: {len(flags) / 6:.0f} fps"


def test_captioning_cameras_publish_one_flat_caption_per_interval_and_the_others_nothing(cameras, host_ip):
    import paho.mqtt.client as mqtt
    seen = {}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, u, f, rc, p=None: c.subscribe("uav/caption/#")
    client.on_message = lambda c, u, m: seen.setdefault(m.topic, []).append((time.time(), json.loads(m.payload)))
    client.connect(host_ip, 1883, 30)
    client.loop_start()
    try:
        topics = {p.mqtt_topic for p in cameras if p.mqtt_topic}
        assert stack.wait_for(lambda: topics <= set(seen), 240, 2), f"no caption on {topics - set(seen)}"
        time.sleep(40)
    finally:
        client.loop_stop()
        client.disconnect()
    assert set(seen) == topics, "a camera without captioning published captions"
    for topic, items in seen.items():
        bad = [p for _t, p in items if not (isinstance(p.get("result"), str) and p["result"].strip() and "metrics" in p)]
        assert not bad, f"{topic}: {len(bad)} of {len(items)} messages are not a caption, e.g. {str(bad[0])[:300]}"
        times = [t for t, _p in items]
        assert len(items) / (times[-1] - times[0] + 1e-9) < 0.5 if len(items) > 3 else True, f"{topic}: more than one message per two seconds"


def test_the_ground_station_lists_the_cameras_with_what_runs_on_them(cameras, gs, gs_url, host_ip):
    data = gs.get(gs_url + "/api/detect-pipelines", params={"host": host_ip}, timeout=30).json()
    by_path = {c["camera"]: c for c in data["cameras"]}
    for plan in cameras:
        card = by_path[plan.rtsp_path]
        assert card["state"] == "RUNNING" and card["pipeline_name"] == plan.pipeline
        assert card["captioning"] is bool(plan.mqtt_topic) and card["mqtt_topic"] == plan.mqtt_topic
        assert card["overlay"] is (plan.overlay) and card["label"] == plan.request["parameters"]["overlay_label"][0]
        if plan.mqtt_topic:
            assert card["max_new_tokens"] == int(plan.request["parameters"]["captioner_generation_config"].split(",")[0].split("=")[1])


def test_the_flight_summary_reports_the_captions_with_camera_filter_window_and_pdf(cameras, gs, gs_url, host_ip):
    captioning = [p.rtsp_path for p in cameras if p.mqtt_topic]
    if not captioning:
        pytest.skip("no captioning camera in the camera file")
    sessions = gs.get(gs_url + "/api/sessions", timeout=15).json()
    had = any(s["host"] == host_ip for s in sessions["sessions"])
    if not had:
        reply = gs.post(gs_url + "/api/sessions", json={"host": host_ip, "label": "e2e", "boot_id": sessions["boot_id"]}, timeout=15)
        assert reply.status_code == 200, reply.text

    def summary(cams, minutes=15):
        return gs.post(gs_url + "/api/summary", json={"host": host_ip, "cameras": cams, "window_minutes": minutes}, timeout=60).json()
    try:
        assert stack.wait_for(lambda: all(summary([c])["total_captions"] > 0 for c in captioning), 360, 10), "the summary stayed empty"
        both = summary(captioning)
        assert set(both["camera_breakdown"]) == set(captioning) and both["total_captions"] == sum(v["captions"] for v in both["camera_breakdown"].values())
        one = summary(captioning[:1])
        assert set(one["camera_breakdown"]) == set(captioning[:1])
        assert summary(captioning, 1)["window_minutes"] == 1 and summary(captioning, 1)["total_captions"] <= both["total_captions"]
        silent = [p.rtsp_path for p in cameras if not p.mqtt_topic]
        if silent:
            assert summary(silent)["total_captions"] == 0
        pdf = gs.get(gs_url + "/api/summary.pdf", params={"host": host_ip, "cameras": ",".join(captioning), "window_minutes": 15}, timeout=60)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    finally:
        if not had:
            gs.delete(gs_url + "/api/sessions", json={"host": host_ip}, timeout=15)


def test_video_search_finds_the_live_streams_and_plays_them_back(cameras, gs, gs_url, host_ip):
    status = gs.get(gs_url + "/api/search/status", timeout=15).json()
    if not status.get("enabled"):
        pytest.skip("video search is not enabled (make up-vss)")
    sync = gs.post(gs_url + "/api/search/live-sync", json={"host": host_ip}, timeout=30)
    assert sync.status_code == 200, sync.text
    want = {p.rtsp_path for p in cameras}

    def streams():
        hosts = gs.get(gs_url + "/api/search/live-sync", timeout=15).json()["hosts"]
        got = {s["camera"]: s for s in hosts.get(host_ip, {}).get("streams", [])}
        ready = {c for c, s in got.items() if c in want and s["state"] == "running" and s["embeddings_created"] > 0}
        # every camera is registered; a camera that was not publishing yet when VSS first connected may still be retrying
        return ready if want <= set(got) and ready else None
    ready = stack.wait_for(streams, 300, 10)
    assert ready, "VSS has no running stream with embeddings"

    def hits(camera):
        reply = gs.post(gs_url + "/api/search", json={"query": "a road with cars", "host": host_ip, "camera": camera}, timeout=120).json()
        return reply.get("results") or []

    # a scene may have nothing matching the query, so ask each camera and need one with a hit
    found = stack.wait_for(lambda: {c: r for c in sorted(ready) if (r := hits(c))} or None, 180, 10)
    assert found, "the search returned nothing for any camera"
    camera, result = next(iter(found.items()))
    assert all(r["camera"] == camera for r in result), "the camera filter leaked other cameras"
    hit = result[0]
    assert hit["camera"] == camera and hit["host"] == host_ip
    thumb = gs.get(gs_url + hit["thumbnail_url"], timeout=60)
    assert thumb.status_code == 200 and thumb.headers["content-type"].startswith("image/")
    video = gs.get(gs_url + hit["video_proxy_url"], headers={"Range": "bytes=0-65535"}, timeout=60)
    assert video.status_code in (200, 206) and video.headers["content-type"].startswith("video/")

