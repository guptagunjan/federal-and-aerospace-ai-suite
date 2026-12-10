# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LP-01..: pipelines through the REST API: lifecycle, RTSP output, the rc3 request contract, bad input, captions.

Every pipeline started here streams to uav-test-* and is deleted after the test (cleanup_pipelines).
"""
import json
import subprocess
import re
import time

import pytest

from lib import stack, va

pytestmark = pytest.mark.needs_docker
CPU = "uav_object_detection_cpu"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_n = iter(range(10_000))


def path():
    return f"uav-test-{next(_n)}-{int(time.time()) % 100000}"


@pytest.fixture
def running(cleanup_pipelines):
    """A running CPU detection pipeline: (client, instance id, stream path)."""
    stream = path()
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream))
    assert reply.status_code == 200, reply.text
    instance = stack.instance_id(reply)
    assert cleanup_pipelines.wait_running(instance, 120), cleanup_pipelines.state(instance)
    return cleanup_pipelines, instance, stream


# ── lifecycle ─────────────────────────────────────────────────────────────────

def test_start_returns_the_instance_id_as_a_uuid(running):
    _, instance, _ = running
    assert UUID.match(instance), instance


def test_a_started_pipeline_runs_and_processes_frames(running):
    dlsps, instance, _ = running
    state = stack.wait_for(lambda: (s := dlsps.state(instance)) if dlsps.state(instance).get("frame_fps", 0) > 0 else None, 30, 1)
    assert state and state["state"] == "RUNNING" and state["avg_fps"] > 0.2


def test_the_instance_echoes_the_request_it_was_started_with(running):
    dlsps, instance, stream = running
    info = dlsps.instance(instance)
    assert (info["name"], info["version"]) == ("user_defined_pipelines", CPU)
    assert info["request"]["parameters"]["rtsp_location"] == f"rtsp://mediamtx:8555/{stream}"
    assert info["request"]["parameters"]["video"] == f"{stack.RESOURCES}/videos/uav_sample_front.avi"
    assert "gvadetect device=CPU" in info["launch_command"]


def test_the_stream_is_h264_on_the_nginx_rtsp_port(running, host_ip):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    _, _, stream = running
    video = stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{stream}", timeout=8), 40, 1)
    assert video and video["codec_name"] == "h264" and video["width"] >= 640


def test_a_stopped_pipeline_ends_and_its_stream_goes_away(running, host_ip):
    dlsps, instance, stream = running
    assert dlsps.stop(instance).status_code == 200
    state = dlsps.wait_state(instance, {"ABORTED", "COMPLETED", "ERROR"}, 30)
    assert state and state["state"] == "ABORTED"
    if stack.have("ffprobe"):
        assert stack.wait_for(lambda: stack.rtsp_probe(f"rtsp://{host_ip}:8555/{stream}", timeout=5) is None, 20, 2)


def test_a_stopped_pipeline_is_not_counted_as_active(running):
    dlsps, instance, _ = running
    dlsps.stop(instance)
    dlsps.wait_state(instance, {"ABORTED"}, 30)
    active = [s["id"] for s in dlsps.status() if s["state"] in ("RUNNING", "QUEUED", "STARTING")]
    assert instance not in active


def test_two_pipelines_run_side_by_side_on_different_paths(cleanup_pipelines):
    ids = []
    for _ in range(2):
        reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path()))
        assert reply.status_code == 200, reply.text
        ids.append(stack.instance_id(reply))
    assert len(set(ids)) == 2
    for instance in ids:
        assert cleanup_pipelines.wait_running(instance, 120), cleanup_pipelines.state(instance)


def test_a_second_start_on_a_used_stream_path_takes_the_stream_over_and_the_first_ends_in_error(cleanup_pipelines):
    """mediamtx hands the path to the newer publisher; over TCP the first pipeline notices and stops (UDP would keep running unseen).
    Two cameras must not share a path anyway (camera_config rejects duplicates)."""
    stream = path()
    first = stack.instance_id(cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream)))
    assert cleanup_pipelines.wait_running(first, 120)
    second = cleanup_pipelines.start(CPU, stack.pipeline_body(path=stream))
    assert second.status_code == 200
    assert cleanup_pipelines.wait_state(first, {"ERROR", "ABORTED"}, 60), "the first publisher kept running unseen"
    assert cleanup_pipelines.wait_running(stack.instance_id(second), 60)


def test_deleting_an_unknown_instance_is_a_client_error(dlsps):
    assert dlsps.delete("/pipelines/00000000-0000-0000-0000-000000000000").status_code == 404
    assert dlsps.delete("/pipelines/not-an-id").status_code in (400, 404, 422)


def test_deleting_by_pipeline_name_and_number_is_not_the_way_and_nothing_stops(running):
    """uav-manage-pipelines skill: DELETE uses the instance id, not /pipelines/{name}/{id}."""
    dlsps, instance, _ = running
    assert dlsps.delete(f"/pipelines/user_defined_pipelines/{CPU}/{instance}").status_code in (400, 404, 405)
    assert dlsps.state(instance)["state"] == "RUNNING"


def test_the_status_list_has_the_instance_with_its_state(running):
    dlsps, instance, _ = running
    entry = next(s for s in dlsps.status() if s["id"] == instance)
    assert entry["state"] == "RUNNING" and {"avg_fps", "elapsed_time", "start_time"} <= set(entry)


# ── the RTSP output (gop_size, encoder_bitrate are parameters of the pipeline's own encoder) ─────────────────

def _keyframe_gaps_and_rate(path_name, seconds=6):
    """(frames between keyframes, bit/s) of the pushed stream, measured inside the pipeline server container (ffmpeg is there)."""
    script = (f"ffmpeg -v error -rtsp_transport tcp -i rtsp://mediamtx:8555/{path_name} -t {seconds} -c copy -f mpegts -y /tmp/{path_name}.ts && "
              f"ffprobe -v error -select_streams v:0 -show_entries packet=flags -of csv=p=0 /tmp/{path_name}.ts && stat -c %s /tmp/{path_name}.ts && rm -f /tmp/{path_name}.ts")
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", script, timeout=90).stdout.split()
    size = int(out[-1])
    flags = out[:-1]
    keys = [i for i, f in enumerate(flags) if "K" in f]
    return [b - a for a, b in zip(keys, keys[1:])], size * 8 / seconds


@pytest.mark.parametrize("gop", [8, 40])
def test_gop_size_shapes_the_rtsp_stream(cleanup_pipelines, gop):
    """The 2.0 image's own RTSP chain ignores encode-gop-size; the pipeline's encoder obeys gop_size."""
    name = path()
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=name, extra={"gop_size": gop}))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 120)
    time.sleep(4)
    gaps, _rate = _keyframe_gaps_and_rate(name)
    assert gaps and set(gaps) == {gop}, f"keyframes every {gaps} frames, wanted {gop}"


def test_the_stream_has_the_bitrate_that_keeps_1080p_sharp(cleanup_pipelines):
    """The image's own chain gives 128 kbit/s (blurry); 1.0 streamed about 10 Mbit/s at 30 fps."""
    name = path()
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=name))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 120)
    time.sleep(4)
    _gaps, rate = _keyframe_gaps_and_rate(name)
    assert 5e6 <= rate <= 14e6, f"{rate / 1e6:.1f} Mbit/s"


def test_the_pushed_stream_decodes_without_errors(cleanup_pipelines):
    """Pushed over UDP, lost packets corrupted macroblocks under load; rtspclientsink uses TCP (protocols=tcp)."""
    name = path()
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=name))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 120)
    time.sleep(4)
    script = (f"ffmpeg -v error -rtsp_transport tcp -i rtsp://mediamtx:8555/{name} -t 12 -c copy -f mpegts -y /tmp/{name}.ts && "
              f"ffmpeg -v error -i /tmp/{name}.ts -f null - 2>&1 | wc -l; rm -f /tmp/{name}.ts")
    assert stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", script, timeout=90).stdout.split()[-1] == "0"


def _telemetry_block_colourfulness(name):
    """Saturated pixels in the top-left block where the telemetry text sits (coloured label backgrounds)."""
    out = subprocess.run(["docker", "exec", stack.DLSPS_CONTAINER, "ffmpeg", "-v", "error", "-rtsp_transport", "tcp", "-i", f"rtsp://mediamtx:8555/{name}",
                          "-frames:v", "1", "-vf", "crop=160:190:0:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=60).stdout
    assert len(out) == 160 * 190 * 3, "no frame"
    return sum(1 for i in range(0, len(out), 3) if max(out[i:i + 3]) - min(out[i:i + 3]) > 120)


def test_overlay_false_removes_the_telemetry_text_and_keeps_the_detection_log(cleanup_pipelines):
    log = f"{stack.RESOURCES}/uav-test-overlay.jsonl"
    seen = {}
    try:
        for label, extra in (("on", {}), ("off", {"overlay": '{"overlay":false}'})):
            name = path()
            body = stack.pipeline_body(path=name, extra=extra, destination_extra={"metadata": {"type": "file", "path": log, "format": "json-lines"}} if label == "off" else None)
            reply = cleanup_pipelines.start(CPU, body)
            assert reply.status_code == 200, reply.text
            instance = stack.instance_id(reply)
            assert cleanup_pipelines.wait_running(instance, 120)
            time.sleep(5)
            seen[label] = _telemetry_block_colourfulness(name)
            cleanup_pipelines.stop(instance)
        rows = [json.loads(line) for line in stack.docker_exec(stack.DLSPS_CONTAINER, "cat", log).stdout.splitlines() if line.strip()]
    finally:
        stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", log)
    assert seen["on"] > 400 and seen["off"] < seen["on"] / 5, seen
    labels = {o["detection"]["label"] for row in rows for o in row.get("objects", [])}
    assert labels and not any(label.startswith(("Name", "Frame", "ALT")) for label in labels), "the log holds detections only"


# ── the request contract (rc3) ────────────────────────────────────────────────

def test_a_metadata_path_below_the_resources_folder_is_accepted(cleanup_pipelines):
    log = f"{stack.RESOURCES}/uav-test-meta.jsonl"
    body = stack.pipeline_body(path=path(), destination_extra={"metadata": {"type": "file", "path": log, "format": "json-lines"}})
    try:
        reply = cleanup_pipelines.start(CPU, body)
        assert reply.status_code == 200, reply.text
        assert cleanup_pipelines.wait_running(stack.instance_id(reply), 120)
        cleanup_pipelines.stop(stack.instance_id(reply))
    finally:
        stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", log)


@pytest.mark.parametrize("bad", ["/tmp/uav-test.jsonl", "/etc/passwd", f"{stack.RESOURCES}/../escape.jsonl", "relative.jsonl", "/home/pipeline-server/resourcesX/a.jsonl"])
def test_a_metadata_path_outside_the_resources_folder_is_rejected(cleanup_pipelines, bad):
    body = stack.pipeline_body(path=path(), destination_extra={"metadata": {"type": "file", "path": bad, "format": "json-lines"}})
    reply = cleanup_pipelines.start(CPU, body)
    assert reply.status_code == 400, f"{bad}: {reply.status_code} {reply.text}"


def test_the_configured_pipelines_do_not_write_metadata_to_disk_by_default(dlsps):
    for p in va.pipeline_config("config-pymavlink"):
        assert p["parameters"]["properties"]["detection_log_path"]["default"] == "/dev/null", p["name"]


def test_a_detection_log_is_written_by_the_parameter_as_well_as_by_a_metadata_destination(cleanup_pipelines):
    """GStreamer refuses a second file-path: a baked one would leave the log empty (see test_pipeline_contract)."""
    for how, make in (("destination", lambda log: stack.pipeline_body(path=path(), destination_extra={"metadata": {"type": "file", "path": log, "format": "json-lines"}})),
                      ("parameter", lambda log: stack.pipeline_body(path=path(), extra={"detection_log_path": log}))):
        log = f"{stack.RESOURCES}/uav-test-log-{how}.jsonl"
        try:
            reply = cleanup_pipelines.start(CPU, make(log))
            assert reply.status_code == 200, reply.text
            instance = stack.instance_id(reply)
            assert cleanup_pipelines.wait_running(instance, 120)
            time.sleep(8)
            size = stack.docker_exec(stack.DLSPS_CONTAINER, "stat", "-c", "%s", log).stdout.strip()
            cleanup_pipelines.stop(instance)
            assert int(size or 0) > 0, f"{how}: the detection log is empty"
        finally:
            stack.docker_exec(stack.DLSPS_CONTAINER, "rm", "-f", log)


def test_a_stream_that_cannot_be_pushed_never_reaches_running(cleanup_pipelines):
    """DLSPS 2.0 answers 200 and fails later (1.0 answered 400); what matters is that no stream is served."""
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path(), extra={"rtsp_location": "rtsp://127.0.0.1:1/uav-test-refused"}))
    if reply.status_code != 200:
        assert reply.status_code in (400, 422)
        return
    end = cleanup_pipelines.wait_state(stack.instance_id(reply), {"ERROR", "ABORTED", "COMPLETED"}, 60)
    assert end and end["state"] == "ERROR", end


def test_a_body_that_is_not_json_is_a_400(dlsps):
    reply = dlsps.http.post(f"{dlsps.base}/pipelines/user_defined_pipelines/{CPU}", data="{nope", headers={"Content-Type": "application/json"}, timeout=15)
    assert reply.status_code in (400, 422)


def test_an_unknown_pipeline_is_not_started(dlsps):
    reply = dlsps.start("uav_object_detection_tpu", stack.pipeline_body(path=path()))
    assert reply.status_code in (400, 404)


BAD_VALUES = [("video", "../x.avi"), ("video", "a b.avi"), ("video", "x.avi ! fakesink"), ("overlay_label", "a;b"),
              ("detection_model", "/etc/passwd"), ("detection_instance_id", "UPPER CASE")]


@pytest.mark.xfail(strict=True, reason="DLSPS 2.0 rc3 inserts parameter values as text and does not enforce the schema (issue for the DLSPS team)")
def test_the_server_refuses_parameter_values_that_break_the_schema(cleanup_pipelines):
    """FINDING (DLSPS 2.0 rc3): parameter values are inserted into the pipeline text as written and the schema is not
    enforced, so a REST caller can set any property and add elements (see the next test). 1.0 answered 400/500."""
    accepted = []
    for name, value in BAD_VALUES:
        reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path(), extra={name: value}))
        if reply.status_code < 400:
            accepted.append(f"{name}={value!r}")
    assert not accepted, f"accepted although the schema forbids them: {accepted}"


@pytest.mark.xfail(strict=True, reason="DLSPS 2.0 rc3 inserts parameter values as text and does not enforce the schema (issue for the DLSPS team)")
def test_a_parameter_cannot_add_an_element_to_the_pipeline(cleanup_pipelines):
    """FINDING (DLSPS 2.0 rc3): `video` = '<file> ! identity name=x' puts a new element into the pipeline."""
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path(), video=f"{stack.RESOURCES}/videos/uav_sample_front.avi ! identity name=injected_element"))
    if reply.status_code >= 400:
        return
    launch = cleanup_pipelines.instance(stack.instance_id(reply))["launch_command"]
    assert "injected_element" not in launch, "a request parameter added an element to the pipeline"


def test_a_missing_video_file_ends_the_pipeline_in_error_instead_of_hanging(cleanup_pipelines):
    reply = cleanup_pipelines.start(CPU, stack.pipeline_body(path=path(), video="uav_not_there.avi"))
    if reply.status_code != 200:
        assert reply.status_code >= 400
        return
    state = cleanup_pipelines.wait_state(stack.instance_id(reply), {"ERROR", "ABORTED", "COMPLETED"}, 60)
    assert state and state["state"] == "ERROR", state


def test_a_second_pipeline_on_the_npu_name_is_known_even_without_an_npu(dlsps):
    assert "uav_object_detection_npu" in dlsps.pipeline_names()


# ── devices ──────────────────────────────────────────────────────────────────

@pytest.mark.needs_gpu
def test_the_gpu_pipeline_runs(cleanup_pipelines):
    reply = cleanup_pipelines.start("uav_object_detection_gpu", stack.pipeline_body(path=path(), extra={"detection_instance_id": "instgpu_test"}))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 180), "no RUNNING within 180 s"


@pytest.mark.needs_npu
def test_the_npu_pipeline_runs(cleanup_pipelines):
    reply = cleanup_pipelines.start("uav_object_detection_npu", stack.pipeline_body(path=path(), extra={"detection_instance_id": "instnpu_test"}))
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 240), "no RUNNING within 240 s"


# ── captioning (needs the VLM) ───────────────────────────────────────────────

@pytest.mark.heavy
def test_a_caption_reaches_mqtt_on_the_requested_topic(cleanup_pipelines, host_ip):
    """The pipeline publishes the caption itself, on the mqtt_topic parameter, as a flat {"result", "metrics"} message."""
    topic = f"uav/caption/test_{int(time.time()) % 100000}"
    body = stack.pipeline_body(path=path(), extra={"mqtt_topic": topic, "captioner_generation_config": "max_new_tokens=30,num_beams=1,do_sample=false,temperature=0.1,repetition_penalty=1.1"})
    reply = cleanup_pipelines.start("uav_object_detection_cpu_cpu", body)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 300)
    message = stack.mqtt_first_message(host_ip, topic, timeout=240, accept=lambda p: stack.caption_of(p) is not None)
    assert message, "no message with a caption within 240 s"
    assert stack.caption_of(message[1]).strip() and "metrics" in json.loads(message[1])


@pytest.mark.heavy
def test_a_captioning_camera_publishes_about_one_message_per_caption(cleanup_pipelines, host_ip):
    """Like DLSPS 1.0: one message per caption (every ~5 s or slower). With a destination.metadata of type mqtt the 2.0 image
    publishes the metadata of EVERY frame (about 10 messages/s of 5 KB), which the broker, the ground station and every browser tab pay for."""
    import paho.mqtt.client as mqtt

    topic = f"uav/caption/rate_{int(time.time()) % 100000}"
    body = stack.pipeline_body(path=path(), extra={"mqtt_topic": topic})
    reply = cleanup_pipelines.start("uav_object_detection_cpu_cpu", body)
    assert reply.status_code == 200, reply.text
    assert cleanup_pipelines.wait_running(stack.instance_id(reply), 300)
    count = {"n": 0}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = lambda c, u, f, rc, p=None: c.subscribe(topic)
    client.on_message = lambda c, u, m: count.__setitem__("n", count["n"] + 1)
    client.connect(host_ip, 1883, 30)
    client.loop_start()
    time.sleep(30)
    client.loop_stop()
    client.disconnect()
    assert count["n"] / 30 <= 1, f"{count['n'] / 30:.1f} MQTT messages per second from one captioning camera"
