# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-07: what the telemetry overlays read and what they draw (the gvapython script the guides tell users to edit)."""

import importlib.util
import sys
import types

import pytest

from lib import repo


class Roi:
    def __init__(self, x, y, w, h, label):
        self.x, self.y, self.w, self.h, self.label, self.confidence = x, y, w, h, label, None


class Frame:
    def __init__(self, width=1920, height=1080):
        self.regions = []
        self._info = types.SimpleNamespace(width=width, height=height)

    def video_info(self):
        return self._info

    def add_region(self, x, y, w, h, label):
        roi = Roi(x, y, w, h, label)
        self.regions.append(roi)
        return roi


def _load(name, filename, monkeypatch, extra_modules=None):
    modules = {"gstgva": types.SimpleNamespace(VideoFrame=Frame)}
    modules.update(extra_modules or {})
    for key, module in modules.items():
        monkeypatch.setitem(sys.modules, key, module)
    spec = importlib.util.spec_from_file_location(name, repo.VA / "gvapython" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pymav(monkeypatch):
    mavutil = types.SimpleNamespace(mavlink_connection=lambda *_a, **_k: None)
    module = _load("overlay_pymavlink", "telemetry-overlay-pymavlink.py", monkeypatch, {"pymavlink": types.SimpleNamespace(mavutil=mavutil)})
    module.mavutil = mavutil
    return module


class FakeMqttClient:
    def __init__(self, *_a, **_k):
        self.subscribed, self.connected_to, self.disconnected = [], None, False

    def subscribe(self, topic):
        self.subscribed.append(topic)

    def connect(self, host, port, keepalive=60):
        self.connected_to = (host, port, keepalive)

    def loop_forever(self):
        pass

    def disconnect(self):
        self.disconnected = True


@pytest.fixture
def sdk(monkeypatch):
    client = types.SimpleNamespace(Client=FakeMqttClient)
    mqtt = types.SimpleNamespace(client=client)
    return _load(
        "overlay_uavsdk", "telemetry-overlay-uavsdk.py", monkeypatch, {"paho": types.SimpleNamespace(mqtt=mqtt), "paho.mqtt": mqtt, "paho.mqtt.client": client}
    )


OVERLAYS = [("pymav", "MavlinkReceiver"), ("sdk", "MqttReceiver")]
DEFAULT_NAMES = {"pymav": "PyMAVLink Telemetry Overlay", "sdk": "SDK Telemetry Overlay"}


# ── what is drawn ────────────────────────────────────────────────


def _overlay(module, receiver_name, monkeypatch):
    monkeypatch.setattr(getattr(module, receiver_name), "start", lambda self: None)
    return module.DrawDynamicText("front-camera-NPU")


@pytest.mark.parametrize("fixture,receiver", OVERLAYS)
def test_one_text_line_per_field_in_the_upper_left_corner(request, monkeypatch, fixture, receiver):
    module = request.getfixturevalue(fixture)
    module.latest_data.update(altitude=12.34, speed=3.456, heading=89.99, latitude=47.3977419, longitude=8.5455938, satellites=11)
    overlay = _overlay(module, receiver, monkeypatch)
    frame = Frame()
    assert overlay.process_frame(frame) is True
    assert [r.label for r in frame.regions] == [
        "Name  : front-camera-NPU",
        "Frame : 1",
        "ALT   : 12.3 m",
        "SPD   : 3.5 m/s",
        "HDG   : 90.0",
        "LAT   : 47.3977419",
        "LON   : 8.5455938",
        "SATS  : 11",
    ]
    assert [(r.x, r.y) for r in frame.regions] == [(10, 20 + 22 * i) for i in range(8)]
    assert all((r.w, r.h, r.confidence) == (1, 1, 1.0) for r in frame.regions)


@pytest.mark.parametrize("fixture,receiver", OVERLAYS)
def test_the_frame_counter_counts_frames(request, monkeypatch, fixture, receiver):
    overlay = _overlay(request.getfixturevalue(fixture), receiver, monkeypatch)
    for expected in (1, 2, 3):
        frame = Frame()
        overlay.process_frame(frame)
        assert frame.regions[1].label == f"Frame : {expected}"


@pytest.mark.parametrize("fixture,receiver", OVERLAYS)
def test_the_overlay_name_defaults_and_is_the_label_argument(request, monkeypatch, fixture, receiver):
    module = request.getfixturevalue(fixture)
    monkeypatch.setattr(getattr(module, receiver), "start", lambda self: None)
    assert module.DrawDynamicText().name == DEFAULT_NAMES[fixture]


@pytest.mark.parametrize("fixture,receiver", OVERLAYS)
def test_the_receiver_runs_in_a_daemon_thread_so_the_pipeline_can_stop(request, monkeypatch, fixture, receiver):
    module = request.getfixturevalue(fixture)
    started = []
    monkeypatch.setattr(getattr(module, receiver), "start", lambda self: started.append(self))
    module.DrawDynamicText()
    assert started and started[0].daemon is True


# ── pymavlink mode: MAVLink messages ──────────────────────────────────────────


def _run_receiver(module, messages):
    """Feed messages through MavlinkReceiver.run() and return latest_data."""
    receiver = module.MavlinkReceiver()
    script = iter(messages)

    class Master:
        def wait_heartbeat(self):
            pass

        def recv_match(self, blocking=True, timeout=None):
            try:
                return next(script)
            except StopIteration:
                receiver.running = False
                return None

    module.mavutil.mavlink_connection = lambda *_a, **_k: Master()
    receiver.run()
    return module.latest_data


def _mav(kind, **fields):
    return types.SimpleNamespace(get_type=lambda: kind, **fields)


def test_global_position_int_gives_relative_altitude_and_heading(pymav):
    data = _run_receiver(pymav, [_mav("GLOBAL_POSITION_INT", relative_alt=12500, hdg=9000)])
    assert data["altitude"] == 12.5 and data["heading"] == 90.0


def test_vfr_hud_gives_ground_speed(pymav):
    assert _run_receiver(pymav, [_mav("VFR_HUD", groundspeed=3.5)])["speed"] == 3.5


def test_gps_raw_int_gives_position_fix_and_satellites(pymav):
    data = _run_receiver(pymav, [_mav("GPS_RAW_INT", lat=473977419, lon=85455938, alt=500000, fix_type=3, satellites_visible=10)])
    assert (data["latitude"], data["longitude"], data["gps_altitude"]) == (47.3977419, 8.5455938, 500.0)
    assert (data["gps_fix"], data["satellites"]) == (3, 10)


def test_other_messages_and_timeouts_change_nothing(pymav):
    before = dict(pymav.latest_data)
    data = _run_receiver(pymav, [None, _mav("ATTITUDE", roll=1.0), None, _mav("HEARTBEAT")])
    assert data == before


def test_listens_where_the_router_broadcasts(pymav):
    seen = []
    pymav.mavutil.mavlink_connection = lambda conn, **_k: (
        seen.append(conn) or types.SimpleNamespace(wait_heartbeat=lambda: None, recv_match=lambda **_k: setattr(receiver, "running", False))
    )
    receiver = pymav.MavlinkReceiver()
    receiver.run()
    assert seen == ["udp:0.0.0.0:14541"]


# ── the customization guide ───────────────────────────────────────────────────


def test_the_guide_describes_what_the_scripts_really_do():
    guide = (repo.VA / "docs/user-guide/uav-vision-analytics/how-to-customize/telemetry-overlay/customize-telemetry-overlay.md").read_text(encoding="utf-8")
    source = (repo.VA / "gvapython/telemetry-overlay-pymavlink.py").read_text(encoding="utf-8")
    for name in ("latest_data", "MavlinkReceiver", "DrawDynamicText", "process_frame", "add_region", "GLOBAL_POSITION_INT", "VFR_HUD", "GPS_RAW_INT"):
        assert name in guide, f"guide does not mention {name}"
        assert name in source, f"{name} is gone from the overlay script but the guide still describes it"


# ── SDK mode: MQTT messages ───────────────────────────────────────────────────


class Message:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload if isinstance(payload, bytes) else payload.encode()


def _on_message(sdk, topic, payload):
    receiver = sdk.MqttReceiver()
    receiver._on_message(receiver.client, None, Message(topic, payload))
    return sdk.latest_data


def test_a_position_message_sets_the_position_fields(sdk):
    data = _on_message(
        sdk, "uav/uav-1/telemetry/position", '{"relative_altitude_m": 12.5, "latitude_deg": 47.1, "longitude_deg": 8.2, "absolute_altitude_m": 500.0}'
    )
    assert (data["altitude"], data["latitude"], data["longitude"], data["gps_altitude"]) == (12.5, 47.1, 8.2, 500.0)


def test_an_attitude_message_sets_the_heading(sdk):
    assert _on_message(sdk, "uav/uav-1/telemetry/attitude", '{"yaw_deg": 271.5}')["heading"] == 271.5


def test_the_speed_is_the_length_of_the_velocity_vector(sdk):
    assert _on_message(sdk, "uav/uav-1/telemetry/velocity", '{"north_m_s": 3, "east_m_s": 4, "down_m_s": 0}')["speed"] == 5.0


def test_a_gps_message_sets_the_satellites_and_fix(sdk):
    data = _on_message(sdk, "uav/uav-1/telemetry/gps", '{"fix_type": 3, "num_satellites": 14}')
    assert (data["satellites"], data["gps_fix"]) == (14, 3)


def test_a_missing_field_falls_back_to_zero(sdk):
    sdk.latest_data["altitude"] = 99
    assert _on_message(sdk, "uav/uav-1/telemetry/position", "{}")["altitude"] == 0.0


@pytest.mark.parametrize("payload", ["not json", b"\xff\xfe", ""])
def test_a_message_that_is_not_json_is_ignored(sdk, payload):
    before = dict(sdk.latest_data)
    assert _on_message(sdk, "uav/uav-1/telemetry/position", payload) == before


def test_an_unknown_message_type_changes_nothing(sdk):
    before = dict(sdk.latest_data)
    assert _on_message(sdk, "uav/uav-1/telemetry/battery", '{"percent": 50}') == before


def test_the_receiver_subscribes_to_the_telemetry_of_its_vehicle_when_connected(sdk):
    receiver = sdk.MqttReceiver()
    receiver._on_connect(receiver.client, None, {}, 0)
    assert receiver.client.subscribed == [f"uav/{sdk.UAV_ID}/telemetry/#"]


def test_a_refused_connection_subscribes_to_nothing(sdk, capsys):
    receiver = sdk.MqttReceiver()
    receiver._on_connect(receiver.client, None, {}, 5)
    assert receiver.client.subscribed == [] and "return code 5" in capsys.readouterr().out


def test_run_connects_to_the_broker_and_stop_disconnects(sdk):
    receiver = sdk.MqttReceiver()
    receiver.run()
    assert receiver.client.connected_to == (sdk.MQTT_BROKER, sdk.MQTT_PORT, 60)
    receiver.stop()
    assert receiver.client.disconnected
