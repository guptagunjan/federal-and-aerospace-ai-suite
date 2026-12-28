# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-05, VA-06: the pipeline manager starts and stops the cameras of the cameras file (against a fake DLSPS)."""

import json
import os
import subprocess
import sys
import types

import pytest
import requests

from lib import fakes, va

m = va.manager()
cc = va.camera_config()
ORIGINAL_BUILD_PLAN = cc.build_plan

CAMERAS = """\
version: 1
cameras:
  - id: front_camera
    detection: {device: npu}
    captioning: {enabled: true, device: gpu}
  - id: back_camera
    detection: {device: cpu}
"""


class Dlsps(fakes.FakeServer):
    """A small stateful DL Streamer Pipeline Server: start returns an id, status follows `states`, delete aborts."""

    def __init__(self):
        super().__init__()
        self.instances = {}
        self.start_status = {}  # pipeline name -> (http status, body) to answer with
        self.state_for = {}  # pipeline name -> state after start (default RUNNING)
        self.counter = 0
        self.add("POST", r"/pipelines/user_defined_pipelines/(?P<name>[^/]+)", self._start)
        self.add("GET", r"/pipelines/status", lambda *_: (200, [{"id": i, "state": d["state"], "avg_fps": 25.0} for i, d in self.instances.items()]))
        self.add("GET", r"/pipelines/[^/]+/status", self._state)
        self.add("GET", r"/pipelines/[^/]+", self._detail)
        self.add("DELETE", r"/pipelines/[^/]+", self._delete)

    def _start(self, path, _query, body):
        name = path.rsplit("/", 1)[1]
        if name in self.start_status:
            return self.start_status[name]
        self.counter += 1
        instance_id = f"id{self.counter}"
        self.instances[instance_id] = {"state": self.state_for.get(name, "RUNNING"), "name": name, "request": body}
        return 200, instance_id

    def _state(self, path, *_):
        instance = self.instances.get(path.split("/")[2])
        return (200, {"state": instance["state"]}) if instance else (404, {})

    def _detail(self, path, *_):
        instance = self.instances.get(path.rsplit("/", 1)[1])
        if not instance:
            return 404, {}
        return 200, {"request": {"pipeline": {"name": "user_defined_pipelines", "version": instance["name"]}, **instance["request"]}}

    def _delete(self, path, *_):
        instance = self.instances.get(path.rsplit("/", 1)[1])
        if instance:
            instance["state"] = "ABORTED"
        return 200, {}

    def posted(self):
        return [(p.rsplit("/", 1)[1], b) for method, p, _q, b in self.requests if method == "POST"]

    def deleted(self):
        return [p.rsplit("/", 1)[1] for method, p, _q, _b in self.requests if method == "DELETE"]


@pytest.fixture
def server():
    s = Dlsps().start()
    yield s
    s.stop()


@pytest.fixture(autouse=True)
def fast_manager(monkeypatch, server):
    """Point the manager at the fake server, remove the waits, and skip file checks (the files live in the container)."""
    base = server.url
    monkeypatch.setattr(m, "PIPELINE_SERVER_URL", base)
    monkeypatch.setattr(m, "PIPELINE_BASE_URL", f"{base}/pipelines/user_defined_pipelines")
    monkeypatch.setattr(m, "PIPELINE_DELETE_URL", f"{base}/pipelines/{{instance_id}}")
    monkeypatch.setattr(m, "PIPELINE_STATUS_URL", f"{base}/pipelines/{{instance_id}}/status")
    monkeypatch.setattr(m, "PIPELINE_INFO_URL", f"{base}/pipelines/{{instance_id}}")
    monkeypatch.setattr(m, "ALL_STATUS_URL", f"{base}/pipelines/status")
    for name, value in dict(
        START_READY_TIMEOUT=2, STOP_WAIT_TIMEOUT=2, STREAM_RELEASE_DELAY=0, START_RETRY_DELAY=0, START_ATTEMPTS=3, RTSP_PROBE_RETRIES=1
    ).items():
        monkeypatch.setattr(m, name, value)
    monkeypatch.setattr(m.time, "sleep", lambda _s: None)
    original = cc.build_plan
    monkeypatch.setattr(cc, "build_plan", lambda config, **kw: original(config, **{**kw, "check_files": False}))
    monkeypatch.setenv("NPU_DEVICE", "/dev/accel/accel0")
    m.running_instances.clear()
    yield
    m.running_instances.clear()


@pytest.fixture
def cameras_file(tmp_path):
    f = tmp_path / "cameras.yaml"
    f.write_text(CAMERAS)
    return f


def plans(text=CAMERAS, **kw):
    return cc.build_plan(cc.parse_config(__import__("yaml").safe_load(text)), check_files=False, **kw)


# ── configuration reload ──────────────────────────────────────────────────────


def test_the_file_is_loaded_on_demand(cameras_file, capsys):
    active = m.ActiveConfig(str(cameras_file))
    assert active.refresh(force=True) is True
    assert [p.camera_id for p in active.plans] == ["front_camera", "back_camera"]
    assert "2 camera(s) enabled" in capsys.readouterr().out


def test_an_unchanged_file_is_not_reloaded(cameras_file):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    assert active.refresh() is False
    assert active.refresh(force=True, quiet=True) is False  # same plan again: nothing changed


def test_an_edited_file_is_picked_up(cameras_file):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    cameras_file.write_text(CAMERAS + "  - id: bottom_camera\n")
    os.utime(cameras_file, ns=(1, os.stat(cameras_file).st_mtime_ns + 10**9))
    assert active.refresh() is True
    assert len(active.plans) == 3


def test_a_broken_edit_never_replaces_a_working_configuration(cameras_file, capsys):
    active = m.ActiveConfig(str(cameras_file))
    active.refresh(force=True)
    good = list(active.plans)
    cameras_file.write_text("cameras: [")
    assert active.refresh(force=True) is False
    assert active.plans == good
    assert "keeping the previous configuration" in capsys.readouterr().out


def test_a_broken_file_at_the_start_leaves_nothing_to_start(tmp_path, capsys):
    f = tmp_path / "c.yaml"
    f.write_text("cameras:\n  - id: A\n")
    active = m.ActiveConfig(str(f))
    assert active.refresh(force=True) is False and active.plans == []
    assert "nothing to start" in capsys.readouterr().out


def test_a_missing_live_camera_is_left_out_with_a_warning(tmp_path, monkeypatch, capsys):
    resources = tmp_path / "resources"
    for rel in ("videos/uav_sample_front.avi", "models/yolo11s/yolo11s_openvino_model/yolo11s.xml"):
        (resources / rel).parent.mkdir(parents=True, exist_ok=True)
        (resources / rel).write_text("x")
    f = tmp_path / "c.yaml"
    f.write_text("cameras:\n  - id: a\n  - id: cam\n    device: /dev/video9\n")
    monkeypatch.setattr(cc, "_device_problem", lambda d: f"camera device {d} not found")
    monkeypatch.setattr(cc, "build_plan", lambda config, **kw: ORIGINAL_BUILD_PLAN(config, **{**kw, "resources_dir": str(resources)}))
    active = m.ActiveConfig(str(f))
    active.refresh(force=True)
    assert [p.camera_id for p in active.plans] == ["a"]
    assert "WARNING cameras[cam]" in capsys.readouterr().out


# ── start ─────────────────────────────────────────────────────────────────────


def test_cameras_start_one_after_the_other_in_file_order(server):
    m.start_cameras(plans())
    assert [name for name, _ in server.posted()] == ["uav_object_detection_npu_gpu", "uav_object_detection_cpu"]
    assert set(m.running_instances) == {"front_camera", "back_camera"}


def test_the_second_camera_is_not_started_before_the_first_is_running(server):
    """Starting several VLM pipelines at once made their GPU loads collide and crashed the pipeline server."""
    m.start_cameras(plans())
    order = [(method, path.rsplit("/", 1)[1]) for method, path, _q, _b in server.requests if method in ("POST", "GET")]
    first, second = [i for i, (method, _) in enumerate(order) if method == "POST"][:2]
    assert any(method == "GET" for method, _ in order[first + 1 : second]), f"no status check between the two starts: {order}"


def test_the_request_sent_is_the_one_the_parser_built(server):
    expected = plans()
    m.start_cameras(expected)
    assert [body for _, body in server.posted()] == [p.request for p in expected]


def test_a_rejected_request_is_not_retried_and_the_next_camera_still_starts(server, capsys):
    server.start_status["uav_object_detection_npu_gpu"] = (400, "invalid parameter")
    m.start_cameras(plans())
    names = [n for n, _ in server.posted()]
    assert names.count("uav_object_detection_npu_gpu") == 1, "a bad request must not be retried"
    assert "uav_object_detection_cpu" in names
    assert set(m.running_instances) == {"back_camera"}
    assert "not retried" in capsys.readouterr().out


def test_a_pipeline_that_ends_in_error_is_deleted_and_retried_then_given_up(server, capsys):
    server.state_for["uav_object_detection_cpu"] = "ERROR"
    m.start_cameras(plans("cameras:\n  - id: a\n    detection: {device: cpu}\n"))
    assert [n for n, _ in server.posted()] == ["uav_object_detection_cpu"] * m.START_ATTEMPTS
    assert len(server.deleted()) == m.START_ATTEMPTS, "a failed instance must be removed before the retry"
    assert m.running_instances == {}
    assert "Giving up" in capsys.readouterr().out


def test_a_server_that_is_not_reachable_does_not_crash_the_manager(monkeypatch, capsys):
    monkeypatch.setattr(m, "PIPELINE_BASE_URL", "http://127.0.0.1:9/pipelines/user_defined_pipelines")
    m.start_cameras(plans())
    assert m.running_instances == {}
    assert "Failed to start camera" in capsys.readouterr().out


def test_npu_cameras_are_skipped_on_a_machine_without_an_npu(server, monkeypatch, capsys):
    monkeypatch.setenv("NPU_DEVICE", "/dev/null")
    m.start_cameras(plans())
    assert [n for n, _ in server.posted()] == ["uav_object_detection_cpu"]
    assert "NPU_DEVICE not available" in capsys.readouterr().out


def test_live_camera_npu_pipelines_are_skipped_without_an_npu_as_well(server, monkeypatch):
    """The skip tests `uav_object_detection_npu*` only; `uav_camera_npu*` would start and fail inside DLSPS."""
    monkeypatch.setenv("NPU_DEVICE", "/dev/null")
    m.start_cameras(plans("cameras:\n  - id: cam\n    device: /dev/video0\n    detection: {device: npu}\n"))
    assert server.posted() == [], "a live-camera NPU pipeline was started although there is no NPU"


# ── stop ──────────────────────────────────────────────────────────────────────


def test_stop_deletes_every_started_pipeline_and_forgets_them(server):
    m.start_cameras(plans())
    started = set(m.running_instances.values())
    m.stop_cameras()
    assert set(server.deleted()) == started and m.running_instances == {}
    assert all(i["state"] == "ABORTED" for i in server.instances.values())


def test_stop_without_running_cameras_is_harmless(server, capsys):
    m.stop_cameras()
    assert server.deleted() == [] and "nothing to stop" in capsys.readouterr().out


def test_start_after_stop_starts_fresh_instances(server):
    m.start_cameras(plans())
    m.stop_cameras()
    m.start_cameras(plans())
    assert len(server.instances) == 4 and len(m.running_instances) == 2


# ── arm trigger ───────────────────────────────────────────────────────────────


def _msg(type_, autopilot, base_mode=0, sysid=1):
    return types.SimpleNamespace(type=type_, autopilot=autopilot, base_mode=base_mode, get_srcSystem=lambda: sysid, get_srcComponent=lambda: 1)


MAVUTIL = types.SimpleNamespace(mavlink=types.SimpleNamespace(MAV_TYPE_GCS=6, MAV_AUTOPILOT_INVALID=8, MAV_MODE_FLAG_SAFETY_ARMED=128))
VEHICLE_DISARMED, VEHICLE_ARMED = _msg(2, 12, 0), _msg(2, 12, 128)
GCS_ARMED_BIT = _msg(6, 8, 128, sysid=255)


def test_only_the_vehicles_autopilot_counts_as_a_heartbeat():
    """QGroundControl sends heartbeats with the armed bit; reacting to them restarts the pipelines in a loop."""
    assert m._is_vehicle_heartbeat(VEHICLE_ARMED, MAVUTIL)
    assert not m._is_vehicle_heartbeat(GCS_ARMED_BIT, MAVUTIL)
    assert not m._is_vehicle_heartbeat(_msg(2, 8, 0), MAVUTIL)


class Active:
    def __init__(self, plans_):
        self.plans, self.refreshed = plans_, 0

    def refresh(self, force=False, quiet=False):
        self.refreshed += 1
        return False


@pytest.fixture
def recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "start_cameras", lambda p: calls.append(("start", len(p))))
    monkeypatch.setattr(m, "stop_cameras", lambda: calls.append(("stop",)))
    monkeypatch.setattr(m, "print_stream_urls", lambda p: None)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    return calls


def _install_mavlink(monkeypatch, script):
    iterator = iter(script)

    class Master:
        def recv_match(self, **_kw):
            try:
                return next(iterator)
            except StopIteration:
                raise KeyboardInterrupt from None

    module = types.ModuleType("pymavlink")
    module.mavutil = types.SimpleNamespace(mavlink=MAVUTIL.mavlink, mavlink_connection=lambda s: Master())
    monkeypatch.setitem(sys.modules, "pymavlink", module)
    monkeypatch.setitem(sys.modules, "pymavlink.mavutil", module.mavutil)


def test_arm_starts_the_cameras_and_disarm_stops_them(monkeypatch, recorded):
    _install_mavlink(monkeypatch, [VEHICLE_DISARMED, VEHICLE_DISARMED, VEHICLE_ARMED, VEHICLE_ARMED, VEHICLE_DISARMED])
    m.monitor_vehicle(Active(["p1", "p2"]))
    assert recorded[:3] == [("stop",), ("start", 2), ("stop",)], recorded
    # the last stop is the clean-up at exit
    assert recorded.count(("start", 2)) == 1


def test_a_ground_station_heartbeat_with_the_armed_bit_changes_nothing(monkeypatch, recorded):
    _install_mavlink(monkeypatch, [VEHICLE_DISARMED, GCS_ARMED_BIT, GCS_ARMED_BIT, VEHICLE_DISARMED])
    m.monitor_vehicle(Active(["p"]))
    assert ("start", 1) not in recorded


def test_heartbeats_of_another_system_are_ignored(monkeypatch, recorded):
    _install_mavlink(monkeypatch, [VEHICLE_DISARMED, _msg(2, 12, 128, sysid=2), _msg(2, 12, 128, sysid=2)])
    m.monitor_vehicle(Active(["p"]))
    assert ("start", 1) not in recorded


def test_the_file_is_read_again_at_every_arming(monkeypatch, recorded):
    _install_mavlink(monkeypatch, [VEHICLE_DISARMED, VEHICLE_ARMED, VEHICLE_DISARMED, VEHICLE_ARMED])
    active = Active(["p"])
    m.monitor_vehicle(active)
    assert active.refreshed >= 2


# ── command line ──────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _own_lock_file(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "LOCK_FILE", str(tmp_path / "manager.lock"))


def run_main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["pipeline_manager.py", *args])
    monkeypatch.setattr(m, "_install_signal_handlers", lambda: None)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    return m.main()


def test_start_now_starts_without_a_vehicle_and_stops_on_ctrl_c(monkeypatch, server, cameras_file):
    calls = []

    def interrupt(_seconds):
        calls.append(_seconds)
        if len(calls) == 1:  # Ctrl+C arrives while the manager waits; the clean-up sleeps must not be interrupted
            raise KeyboardInterrupt from None

    monkeypatch.setattr(m.time, "sleep", interrupt)
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 0
    assert len(server.posted()) == 2
    assert len(server.deleted()) == 2, "Ctrl+C must stop the cameras it started"


def test_a_second_manager_refuses_to_start_and_leaves_the_running_cameras_alone(monkeypatch, server, cameras_file, capsys):
    """A second manager POSTs the same stream paths and the pipeline server aborts the running pipelines."""
    first = m._single_instance_lock()
    assert first is not None
    try:
        assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 3
        assert server.posted() == [] and server.deleted() == []
        assert "Another pipeline manager" in capsys.readouterr().out
    finally:
        first.close()


def test_status_works_while_a_manager_runs(monkeypatch, server, cameras_file):
    first = m._single_instance_lock()
    try:
        assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) in (0, 1)
    finally:
        first.close()


def test_the_lock_is_free_again_when_the_manager_ends(monkeypatch, server, cameras_file):
    calls = []

    def interrupt(_seconds):
        calls.append(_seconds)
        if len(calls) == 1:
            raise KeyboardInterrupt from None

    monkeypatch.setattr(m.time, "sleep", interrupt)
    assert run_main(monkeypatch, "--start-now", "--config", str(cameras_file)) == 0
    again = m._single_instance_lock()
    assert again is not None, "a finished or crashed manager must not block the next one"
    again.close()


def test_an_unusable_file_ends_with_exit_2_and_starts_nothing(monkeypatch, server, tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("cameras: []\n")
    assert run_main(monkeypatch, "--start-now", "--config", str(f)) == 2
    assert server.posted() == []


def test_status_compares_the_file_with_what_runs(monkeypatch, server, cameras_file, capsys):
    request = plans()
    for p in request:  # both cameras running as the file asks
        server.instances[f"id-{p.camera_id}"] = {"state": "RUNNING", "name": p.pipeline, "request": p.request}
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 0
    out = capsys.readouterr().out
    assert out.count("yes") == 2 and "not running" not in out and "25.0" in out


def test_status_says_when_a_running_pipeline_differs_from_the_file(monkeypatch, server, cameras_file, capsys):
    changed = json.loads(json.dumps(plans()[0].request))
    changed["parameters"]["captioner_max_new_tokens"] = 999
    server.instances["a"] = {"state": "RUNNING", "name": plans()[0].pipeline, "request": changed}
    run_main(monkeypatch, "--status", "--config", str(cameras_file))
    out = capsys.readouterr().out
    assert "NO: restart to apply the file" in out and "not running" in out


def test_status_without_a_server_and_with_a_bad_file(monkeypatch, cameras_file, tmp_path, capsys):
    monkeypatch.setattr(m, "ALL_STATUS_URL", "http://127.0.0.1:9/pipelines/status")
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 1
    assert "cannot reach the pipeline server" in capsys.readouterr().out
    bad = tmp_path / "bad.yaml"
    bad.write_text("cameras:\n  - id: A\n")
    assert run_main(monkeypatch, "--status", "--config", str(bad)) == 1
    assert "has errors" in capsys.readouterr().out


def test_status_uses_the_pipeline_version_not_the_group_name(monkeypatch, server, cameras_file, capsys):
    """DLSPS reports request.pipeline.name = 'user_defined_pipelines' for every pipeline; the version is the real name."""
    p = plans()[1]
    server.instances["x"] = {"state": "RUNNING", "name": p.pipeline, "request": p.request}
    run_main(monkeypatch, "--status", "--config", str(cameras_file))
    assert p.pipeline in capsys.readouterr().out
    assert "user_defined_pipelines" not in capsys.readouterr().out


def test_stream_urls_are_printed_for_started_cameras_only(monkeypatch, capsys):
    monkeypatch.setattr(m, "HOST_IP", "10.1.2.3")
    monkeypatch.setattr(m, "RTSP_PORT", "8555")
    m.running_instances["front_camera"] = "id1"
    m.print_stream_urls(plans())
    out = capsys.readouterr().out
    assert "rtsp://10.1.2.3:8555/uav-front-camera" in out and "uav/caption/front_camera" in out
    assert "back-camera" not in out


# ── SDK mode: the vehicle arms the cameras over MQTT ─────────────────────────────────────────────────────────


class ScriptedQueue:
    """Stands in for queue.Queue: get() plays the script, then ends the loop like Ctrl+C; put() is recorded."""

    script: list = []
    put_values: list = []

    def __init__(self):
        self.items = list(ScriptedQueue.script)

    def get(self, timeout=None):
        if not self.items:
            raise KeyboardInterrupt
        item = self.items.pop(0)
        if item is m.queue.Empty:
            raise m.queue.Empty
        return item

    def put(self, value):
        ScriptedQueue.put_values.append(value)


class FakeMqtt:
    instances: list = []

    def __init__(self):
        FakeMqtt.instances.append(self)
        self.subscribed, self.started, self.stopped = [], False, False

    def connect(self, host, port, keepalive):
        self.connected = (host, port, keepalive)

    def loop_start(self):
        self.started = True

    def loop_stop(self):
        self.stopped = True

    def subscribe(self, topic):
        self.subscribed.append(topic)


@pytest.fixture
def mqtt_arming(monkeypatch, recorded):
    FakeMqtt.instances.clear()
    ScriptedQueue.put_values = []
    client_module = types.ModuleType("paho.mqtt.client")
    client_module.Client = FakeMqtt
    monkeypatch.setitem(sys.modules, "paho", types.ModuleType("paho"))
    monkeypatch.setitem(sys.modules, "paho.mqtt", types.SimpleNamespace(client=client_module))
    monkeypatch.setitem(sys.modules, "paho.mqtt.client", client_module)
    monkeypatch.setattr(m.queue, "Queue", ScriptedQueue)
    monkeypatch.setenv("UAV_ID", "uav-7")
    monkeypatch.delenv("MQTT_ARM_TOPIC", raising=False)
    return recorded


def test_the_sdk_status_topic_arms_and_disarms_the_cameras(mqtt_arming):
    ScriptedQueue.script = [True, True, False]
    m.monitor_mqtt(Active(["p1"]))
    client = FakeMqtt.instances[0]
    assert mqtt_arming[:3] == [("start", 1), ("stop",), ("stop",)] or mqtt_arming[:2] == [("start", 1), ("stop",)]
    assert mqtt_arming.count(("start", 1)) == 1, "a repeated armed message must not start the cameras twice"
    assert client.started and client.stopped and client.connected == (m.MQTT_BROKER, m.MQTT_PORT, 60)


def test_the_arm_topic_defaults_to_the_status_of_this_uav_and_can_be_overridden(mqtt_arming, monkeypatch):
    ScriptedQueue.script = []
    m.monitor_mqtt(Active(["p"]))
    client = FakeMqtt.instances[0]
    client.on_connect(client, None, {}, 0)
    assert client.subscribed == ["uav/uav-7/telemetry/status"]
    monkeypatch.setenv("MQTT_ARM_TOPIC", "custom/arm")
    m.monitor_mqtt(Active(["p"]))
    second = FakeMqtt.instances[1]
    second.on_connect(second, None, {}, 0)
    assert second.subscribed == ["custom/arm"]


@pytest.mark.parametrize("payload,queued", [(b'{"armed": true}', [True]), (b'{"armed": false}', [False]), (b"nonsense", []), (b'{"other": 1}', [])])
def test_only_a_usable_status_message_reaches_the_arm_queue(mqtt_arming, payload, queued):
    ScriptedQueue.script = []
    m.monitor_mqtt(Active(["p"]))
    client = FakeMqtt.instances[0]
    client.on_message(client, None, types.SimpleNamespace(payload=payload))
    assert ScriptedQueue.put_values == queued


def test_a_config_change_while_armed_is_reported_and_applies_at_the_next_arming(mqtt_arming, capsys):
    class Changing(Active):
        def refresh(self, force=False, quiet=False):
            return not force

    ScriptedQueue.script = [True, m.queue.Empty]
    m.monitor_mqtt(Changing(["p"]))
    assert "applies the next time the vehicle is armed" in capsys.readouterr().out


def test_signal_handlers_turn_sigterm_and_sigint_into_one_clean_shutdown(monkeypatch):
    registered = {}
    monkeypatch.setattr(m.signal, "signal", lambda number, handler: registered.__setitem__(number, handler))
    m._install_signal_handlers()
    assert set(registered) == {m.signal.SIGTERM, m.signal.SIGINT}
    with pytest.raises(KeyboardInterrupt):
        registered[m.signal.SIGTERM](m.signal.SIGTERM, None)


def test_the_shutdown_ignores_further_signals_and_stops_the_cameras(monkeypatch, recorded):
    ignored = []
    monkeypatch.setattr(m.signal, "signal", lambda number, handler: ignored.append((number, handler)))
    m._shutdown()
    assert recorded == [("stop",)] and all(handler == m.signal.SIG_IGN for _, handler in ignored)


def test_main_waits_for_the_vehicle_over_mavlink_or_mqtt_as_configured(monkeypatch, cameras_file, recorded):
    started = []
    monkeypatch.setattr(m, "monitor_vehicle", lambda active: started.append("mavlink"))
    monkeypatch.setattr(m, "monitor_mqtt", lambda active: started.append("mqtt"))
    for source in ("mavlink", "mqtt"):
        monkeypatch.setattr(m, "ARM_SOURCE", source)
        assert run_main(monkeypatch, "--config", str(cameras_file)) == 0
    assert started == ["mavlink", "mqtt"]


# ── edge cases of starting, stopping and the status table ─────────────────────────────────────────────────────


def test_a_missing_file_has_no_modification_time(tmp_path):
    assert m.ActiveConfig(str(tmp_path / "missing.yaml"))._stamp() is None


def test_a_pipeline_whose_status_cannot_be_read_never_reaches_running(monkeypatch, capsys):
    monkeypatch.setattr(m, "START_READY_TIMEOUT", 0.05)
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: (_ for _ in ()).throw(m.requests.ConnectionError("down")))
    assert m._wait_until_running("front", "id1") is False
    assert "not RUNNING after" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["ERROR", "ABORTED"])
def test_a_pipeline_that_fails_while_starting_is_reported(server, capsys, state):
    server.instances["bad"] = {"state": state, "name": "x", "request": {}}
    assert m._wait_until_running("front", "bad") is False
    assert f"failed to start (state {state})" in capsys.readouterr().out


def test_a_stop_that_cannot_reach_the_server_is_reported_and_the_rest_still_stopped(monkeypatch, capsys):
    m.running_instances.update({"a": "id1", "b": "id2"})
    calls = []

    def delete(url, timeout):
        calls.append(url)
        if url.endswith("id1"):
            raise m.requests.ConnectionError("down")
        return types.SimpleNamespace(status_code=200)

    monkeypatch.setattr(m.requests, "delete", delete)
    monkeypatch.setattr(m, "_wait_until_stopped", lambda _i: False)
    m.stop_cameras()
    out = capsys.readouterr().out
    assert "Failed to stop camera 'a'" in out and "did not report stopped" in out and len(calls) == 2
    assert m.running_instances == {}


def test_status_skips_a_pipeline_whose_details_cannot_be_read(monkeypatch, server, cameras_file, capsys):
    server.instances["x"] = {"state": "RUNNING", "name": "uav_object_detection_cpu", "request": {}}
    monkeypatch.setattr(
        m.requests,
        "get",
        lambda url, timeout: (
            types.SimpleNamespace(json=lambda: [{"id": "x", "state": "RUNNING"}])
            if url.endswith("/status")
            else (_ for _ in ()).throw(m.requests.ConnectionError("down"))
        ),
    )
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 0
    assert "not running" in capsys.readouterr().out


def test_status_prints_the_cameras_that_could_not_be_planned_as_warnings(monkeypatch, server, cameras_file, capsys):
    original = cc.build_plan

    def with_warning(config, **kw):
        kw["unavailable"].append("camera 'live': device not found")
        return original(config, **kw)

    monkeypatch.setattr(cc, "build_plan", with_warning)
    assert run_main(monkeypatch, "--status", "--config", str(cameras_file)) == 0
    assert "WARNING camera 'live'" in capsys.readouterr().out


def completed(code, out=b""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=b"")


def test_a_stream_with_a_video_track_is_available(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: completed(0, b"codec_type=video\n"))
    assert m.rtsp_available("rtsp://h/x") is True


def test_a_stream_is_retried_and_then_reported_missing(monkeypatch):
    monkeypatch.setattr(m, "RTSP_PROBE_RETRIES", 2)
    calls = []
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: calls.append(1) or completed(1))
    assert m.rtsp_available("rtsp://h/x") is False and len(calls) == 2


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("ffprobe", 1), FileNotFoundError("ffprobe")])
def test_a_probe_that_cannot_run_counts_as_unavailable(monkeypatch, error):
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(m.subprocess, "run", boom)
    assert m.rtsp_available("rtsp://h/x") is False


def test_a_probe_that_succeeds_without_a_video_track_is_unavailable(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: completed(0, b"nothing"))
    assert m.rtsp_available("rtsp://h/x") is False


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize(
    "reply,expected",
    [(Reply(200, {"state": "ABORTED"}), True), (Reply(404), True), (Reply(200, {"state": "COMPLETED"}), True), (Reply(200, {"state": "ERROR"}), True)],
)
def test_a_stopped_instance_is_reported_stopped(monkeypatch, reply, expected):
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: reply)
    assert m._wait_until_stopped("i") is expected


def test_an_instance_that_keeps_running_times_out(monkeypatch):
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: Reply(200, {"state": "RUNNING"}))
    ticks = iter(range(0, 1000, 100))
    monkeypatch.setattr(m.time, "time", lambda: next(ticks))
    assert m._wait_until_stopped("i") is False


def test_a_status_call_that_fails_is_retried_until_the_deadline(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(m.requests, "get", down)
    ticks = iter(range(0, 1000, 100))
    monkeypatch.setattr(m.time, "time", lambda: next(ticks))
    assert m._wait_until_stopped("i") is False


def test_delete_never_raises(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(m.requests, "delete", down)
    m._delete("i")


@pytest.mark.parametrize(
    "payload,expected",
    [
        (b'{"armed": true}', True),
        (b'{"armed": false}', False),
        (b'{"armed": 0}', False),
        (b'{"other": 1}', None),
        (b"[1]", None),
        (b"nope", None),
        (None, None),
    ],
)
def test_arm_messages_are_read_or_ignored(payload, expected):
    assert m.armed_from_payload(payload) is expected
