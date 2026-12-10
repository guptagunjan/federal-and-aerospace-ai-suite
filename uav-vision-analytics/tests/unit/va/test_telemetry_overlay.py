# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-07: what the telemetry overlays read and what they draw (the gvapython script the guides tell users to edit)."""
import importlib.util
import json
import sys
import types

import pytest

from lib import repo


class Roi:
    def __init__(self, x, y, w, h, label):
        self.x, self.y, self.w, self.h, self.label, self.confidence = x, y, w, h, label, None


class Regions(list):
    def __call__(self):
        return list(self)


class Buffer:
    def __init__(self, meta=True):
        self.meta, self.removed = (object() if meta else None), []

    def get_meta(self, _api):
        return self.meta

    def remove_meta(self, meta):
        self.removed.append(meta)
        return True


class Frame:
    def __init__(self, width=1920, height=1080):
        self.regions = Regions()
        self._VideoFrame__buffer = Buffer()
        self._info = types.SimpleNamespace(width=width, height=height)

    def remove_region(self, roi):
        self.regions.remove(roi)

    def video_info(self):
        return self._info

    def add_region(self, x, y, w, h, label):
        roi = Roi(x, y, w, h, label)
        self.regions.append(roi)
        return roi


def _load(name, filename, monkeypatch, extra_modules=None):
    gobject = types.SimpleNamespace(type_from_name=lambda name: name)
    modules = {"gstgva": types.SimpleNamespace(VideoFrame=Frame), "gi": types.SimpleNamespace(),
               "gi.repository": types.SimpleNamespace(GObject=gobject)}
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
    module = _load("overlay_pymavlink", "telemetry-overlay-pymavlink.py", monkeypatch,
                   {"pymavlink": types.SimpleNamespace(mavutil=mavutil)})
    module.mavutil = mavutil
    return module


# ── what is drawn ────────────────────────────────────────────────

def _overlay(module, receiver_name, monkeypatch):
    monkeypatch.setattr(getattr(module, receiver_name), "start", lambda self: None)
    return module.DrawDynamicText("front-camera-NPU")


@pytest.mark.parametrize("fixture,receiver", [("pymav", "MavlinkReceiver")])
def test_one_text_line_per_field_in_the_upper_left_corner(request, monkeypatch, fixture, receiver):
    module = request.getfixturevalue(fixture)
    module.latest_data.update(altitude=12.34, speed=3.456, heading=89.99, latitude=47.3977419, longitude=8.5455938, satellites=11)
    overlay = _overlay(module, receiver, monkeypatch)
    frame = Frame()
    assert overlay.process_frame(frame) is True
    assert [r.label for r in frame.regions] == [
        "Name  : front-camera-NPU", "Frame : 1", "ALT   : 12.3 m", "SPD   : 3.5 m/s", "HDG   : 90.0",
        "LAT   : 47.3977419", "LON   : 8.5455938", "SATS  : 11"]
    assert [(r.x, r.y) for r in frame.regions] == [(10, 20 + 22 * i) for i in range(8)]
    assert all((r.w, r.h, r.confidence) == (1, 1, 1.0) for r in frame.regions)


@pytest.mark.parametrize("fixture,receiver", [("pymav", "MavlinkReceiver")])
def test_the_frame_counter_counts_frames(request, monkeypatch, fixture, receiver):
    overlay = _overlay(request.getfixturevalue(fixture), receiver, monkeypatch)
    for expected in (1, 2, 3):
        frame = Frame()
        overlay.process_frame(frame)
        assert frame.regions[1].label == f"Frame : {expected}"


@pytest.mark.parametrize("fixture,receiver", [("pymav", "MavlinkReceiver")])
def test_the_overlay_name_defaults_and_is_the_label_argument(request, monkeypatch, fixture, receiver):
    module = request.getfixturevalue(fixture)
    monkeypatch.setattr(getattr(module, receiver), "start", lambda self: None)
    assert module.DrawDynamicText().name == "PyMAVLink Telemetry Overlay"


@pytest.mark.parametrize("fixture,receiver", [("pymav", "MavlinkReceiver")])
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
    pymav.mavutil.mavlink_connection = lambda conn, **_k: seen.append(conn) or types.SimpleNamespace(
        wait_heartbeat=lambda: None, recv_match=lambda **_k: setattr(receiver, "running", False))
    receiver = pymav.MavlinkReceiver()
    receiver.run()
    assert seen == ["udp:0.0.0.0:14541"]


# ── the customization guide ───────────────────────────────────────────────────

def test_the_guide_describes_what_the_scripts_really_do():
    guide = repo.guide("customize-telemetry-overlay.md", "uav-vision-analytics").read_text(encoding="utf-8")
    source = (repo.VA / "gvapython/telemetry-overlay-pymavlink.py").read_text(encoding="utf-8")
    for name in ("latest_data", "MavlinkReceiver", "DrawDynamicText", "process_frame", "add_region", "GLOBAL_POSITION_INT",
                 "VFR_HUD", "GPS_RAW_INT"):
        assert name in guide, f"guide does not mention {name}"
        assert name in source, f"{name} is gone from the overlay script but the guide still describes it"


@pytest.mark.parametrize("fixture,receiver", [("pymav", "MavlinkReceiver")])
def test_overlay_false_hides_boxes_and_text_but_leaves_the_frame_otherwise_alone(request, monkeypatch, fixture, receiver):
    """Runs after the detection log: the boxes (regions and the analytics meta gvawatermark draws) go, no text is added."""
    module = request.getfixturevalue(fixture)
    monkeypatch.setattr(getattr(module, receiver), "start", lambda self: None)
    overlay = module.DrawDynamicText("cam", overlay=False)
    frame = Frame()
    frame.add_region(100, 100, 50, 50, "car")
    meta = frame._VideoFrame__buffer.meta
    assert overlay.process_frame(frame) is True
    assert frame.regions == [] and frame._VideoFrame__buffer.removed == [meta]


def test_both_overlay_scripts_take_the_overlay_switch():
    for name in ("telemetry-overlay-pymavlink.py", "telemetry-overlay-uavsdk.py"):
        text = (repo.VA / "gvapython" / name).read_text(encoding="utf-8")
        assert "overlay=True):" in text and "if not self.overlay" in text and "remove_meta" in text, name
