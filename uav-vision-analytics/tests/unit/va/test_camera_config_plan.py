# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-02: the start requests built from the cameras file (the only thing the manager sends to DLSPS)."""
import itertools
import re

import pytest

from lib import va

cc = va.camera_config()
DEVICES = ("cpu", "gpu", "npu")
VLMS = (None, "cpu", "gpu")
RES = "/home/pipeline-server/resources"


def plan(*cameras, **kw):
    kw.setdefault("check_files", False)
    return cc.build_plan(cc.parse_config({"cameras": list(cameras)}), **kw)


def request_of(camera, **kw):
    return plan(camera, **kw)[0].request


def caption(device="gpu", **kw):
    return {"enabled": True, "device": device, **kw}


@pytest.fixture
def resources(tmp_path):
    """A resources folder with the files a default camera needs."""
    for rel in ("videos/uav_sample_front.avi", "videos/uav_sample_back.avi", "models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
                "models/other/o.xml", "ov_models/gpu/InternVL2-1B/openvino_language_model.xml",
                "ov_models/cpu/InternVL2-1B/openvino_language_model.xml"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    return str(tmp_path)


# ── which pipeline ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_video_camera_selects_the_documented_pipeline(det, vlm):
    camera = {"id": "a", "detection": {"device": det}}
    if vlm:
        camera["captioning"] = caption(vlm)
    result = plan(camera)[0]
    assert result.pipeline == f"uav_object_detection_{det}" + (f"_{vlm}" if vlm else "")


@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_live_camera_selects_the_camera_pipeline(det, vlm):
    camera = {"id": "a", "device": "/dev/video0", "detection": {"device": det}}
    if vlm:
        camera["captioning"] = caption(vlm)
    assert plan(camera)[0].pipeline == f"uav_camera_{det}" + (f"_{vlm}" if vlm else "")


def test_disabled_cameras_are_left_out_and_order_is_kept():
    result = plan({"id": "a"}, {"id": "b", "enabled": False}, {"id": "c", "rtsp_path": "zzz"})
    assert [p.camera_id for p in result] == ["a", "c"]


# ── parameters ────────────────────────────────────────────────────────────────

def test_video_parameter_and_absolute_model_path():
    params = request_of({"id": "a", "video": "uav_sample_back.avi", "detection": {"model": "other/o.xml"}})["parameters"]
    assert params["video"] == f"{RES}/videos/uav_sample_back.avi"     # DLSPS 2.0 replaces the whole location property
    assert params["detection_model"] == f"{RES}/models/other/o.xml"
    assert "device" not in params


def test_live_camera_parameters_and_defaults():
    params = request_of({"id": "a", "device": "/dev/video4"})["parameters"]
    assert params["device"] == "/dev/video4"
    assert params["camera_caps"] == "video/x-raw,width=1280,height=720,framerate=30/1"
    assert "video" not in params
    params = request_of({"id": "a", "device": "/dev/video4", "width": 640, "height": 480, "fps": 15})["parameters"]
    assert params["camera_caps"] == "video/x-raw,width=640,height=480,framerate=15/1"


def test_overlay_label_names_the_camera_and_devices():
    assert request_of({"id": "front_camera", "detection": {"device": "npu"}})["parameters"]["overlay_label"] == ["front-camera-NPU"]
    (label,) = request_of({"id": "front_camera", "detection": {"device": "gpu"}, "captioning": caption("cpu")})["parameters"]["overlay_label"]
    assert label == "front-camera-GPU-CPU-Caption"
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,48}", label)


# ── shared model instances ────────────────────────────────────────────────────

def _inst(*cameras):
    return [p.request["parameters"]["detection_instance_id"] for p in plan(*cameras)]


def test_cameras_with_the_same_device_and_model_share_one_loaded_model():
    a, b = _inst({"id": "a"}, {"id": "b"})
    assert a == b


def test_a_different_device_or_model_gets_its_own_instance():
    ids = _inst({"id": "a"}, {"id": "b", "detection": {"device": "gpu"}}, {"id": "c", "detection": {"model": "other/yolo11s.xml"}},
                {"id": "d", "detection": {"model": "else/yolo11s.xml"}})
    assert len(set(ids)) == 4, "same file name in two folders must not share a model"


def test_instance_ids_satisfy_the_schema_pattern():
    ids = _inst({"id": "a"}, {"id": "b", "detection": {"model": "Weird-Name.v2/Model.xml"}})
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids)


def test_cameras_with_the_same_vlm_share_it_unless_the_caption_length_differs():
    c = lambda i, **k: {"id": i, "captioning": caption(**k)}     # noqa: E731
    ids = [p.request["parameters"]["captioner_instance_id"] for p in plan(c("a"), c("b"), c("c", max_new_tokens=70), c("d", device="cpu"))]
    assert ids[0] == ids[1] and len(set(ids)) == 3
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids)


# ── captions ──────────────────────────────────────────────────────────────────

def test_captioning_parameters():
    result = plan({"id": "front_camera", "captioning": caption("gpu", model="gemma-4-E4B-it-int8-ov", prompt="Count the cars.",
                                                                 max_new_tokens=70)})[0]
    p = result.request["parameters"]
    assert p["captioner_model_path"] == f"{RES}/ov_models/gpu/gemma-4-E4B-it-int8-ov"
    assert p["captioner_prompt"] == "Count the cars."       # DLSPS 2.0 quotes a value with spaces itself
    assert p["captioner_generation_config"].startswith("max_new_tokens=70,")
    assert p["mqtt_topic"] == result.mqtt_topic == "uav/caption/front_camera"
    assert p["mqtt_address"] == "broker:1883"
    assert "destination" not in result.request


def test_caption_topic_can_be_chosen():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/custom", "captioning": caption()})[0]
    assert result.request["parameters"]["mqtt_topic"] == result.mqtt_topic == "uav/caption/custom"


def test_without_captions_no_captioner_parameter_is_sent():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/ignored"})[0]
    assert result.mqtt_topic is None
    assert not [k for k in result.request["parameters"] if k.startswith("captioner_") or k == "mqtt_topic"]


# ── the RTSP output (parameters of the pipeline's own encoder and rtspclientsink) ──────────────────────────

def test_stream_is_pushed_to_mediamtx_and_the_thickness_is_the_watermark_setting():
    params = request_of({"id": "front_camera"}, thickness="4")["parameters"]
    assert params["rtsp_location"] == "rtsp://mediamtx:8555/uav-front-camera"
    assert params["overlay_displ_cfg"] == "thickness=4" and not {"gop_size", "encoder_bitrate"} & set(params)


def test_the_rtsp_server_and_the_broker_come_from_the_environment_of_the_container(monkeypatch):
    import sys
    from lib import repo
    saved = sys.modules["camera_config"]
    for key, value in {"RTSP_HOST": "rtsp-server", "RTSP_PORT": "8554", "MQTT_HOST": "host.docker.internal", "MQTT_PORT": "1884"}.items():
        monkeypatch.setenv(key, value)
    try:
        fresh = va._load("camera_config", repo.VA / "scripts" / "camera_config.py")
        params = fresh.build_plan(fresh.parse_config({"cameras": [{"id": "a", "captioning": {"enabled": True, "device": "gpu"}}]}), check_files=False)[0].request["parameters"]
        assert (params["rtsp_location"], params["mqtt_address"]) == ("rtsp://rtsp-server:8554/uav-a", "host.docker.internal:1884")
    finally:
        sys.modules["camera_config"] = saved


def test_stream_path_can_be_chosen():
    assert plan({"id": "a", "rtsp_path": "my-stream"})[0].rtsp_path == "my-stream"
    assert request_of({"id": "a", "rtsp_path": "my-stream"})["parameters"]["rtsp_location"].endswith(":8555/my-stream")


def test_overlay_false_hides_every_region_in_the_watermark_and_nothing_else_changes():
    on, off = request_of({"id": "a"}), request_of({"id": "a", "overlay": False})
    assert on["parameters"]["overlay_displ_cfg"] == "thickness=6" and off["parameters"]["overlay_displ_cfg"] == "thickness=6,show-roi=none"
    assert {k: v for k, v in off["parameters"].items() if k != "overlay_displ_cfg"} == {k: v for k, v in on["parameters"].items() if k != "overlay_displ_cfg"}
    assert plan({"id": "a", "overlay": False})[0].overlay is False


def test_no_request_carries_a_destination_the_pipelines_would_add_a_second_sink_for():
    """The pipelines publish captions and push the stream themselves; a destination block would add sinks (compat.py of the image)."""
    for det, vlm in itertools.product(DEVICES, VLMS):
        camera = {"id": "a", "detection": {"device": det}, **({"captioning": caption(vlm)} if vlm else {})}
        assert set(request_of(camera)) == {"parameters"}


def test_there_is_no_detection_log_by_default():
    assert request_of({"id": "a"})["parameters"]["detection_log_path"] == "/dev/null"


def test_summary_line_mentions_source_and_devices():
    text = plan({"id": "a", "detection": {"device": "npu"}, "captioning": caption("gpu")})[0].summary
    assert "uav_sample_front.avi" in text and "NPU" in text and "GPU" in text and "InternVL2-1B" in text
    assert "(no captions)" in plan({"id": "a"})[0].summary


# ── files and server pipelines ────────────────────────────────────────────────

def test_a_complete_resources_folder_is_accepted(resources):
    assert plan({"id": "a", "captioning": caption("gpu")}, resources_dir=resources, check_files=True)


def test_missing_files_are_all_reported(resources, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "captioning": caption("gpu")}, resources_dir=str(empty), check_files=True)
    text = str(info.value)
    assert "video not found" in text and "detection model not found" in text and "captioning model not found" in text


def test_missing_vlm_for_the_chosen_device_only(resources):
    import os
    os.remove(f"{resources}/ov_models/cpu/InternVL2-1B/openvino_language_model.xml")
    os.rmdir(f"{resources}/ov_models/cpu/InternVL2-1B")
    assert plan({"id": "a", "captioning": caption("gpu")}, resources_dir=resources, check_files=True)
    with pytest.raises(cc.ConfigError, match="captioning model not found"):
        plan({"id": "a", "captioning": caption("cpu")}, resources_dir=resources, check_files=True)


def test_a_missing_live_camera_is_a_warning_when_others_can_start(monkeypatch, resources):
    monkeypatch.setattr(cc, "_device_problem", lambda device: f"camera device {device} not found")
    left_out = []
    result = plan({"id": "a"}, {"id": "cam", "device": "/dev/video9"}, resources_dir=resources, check_files=True, unavailable=left_out)
    assert [p.camera_id for p in result] == ["a"]
    assert left_out and "cam" in left_out[0] and "/dev/video9" in left_out[0]
    with pytest.raises(cc.ConfigError, match="not found"):
        plan({"id": "a"}, {"id": "cam", "device": "/dev/video9"}, resources_dir=resources, check_files=True)


def test_a_pipeline_the_server_does_not_have_is_an_error_with_a_hint():
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "device": "/dev/video0", "detection": {"device": "cpu"}}, pipelines={"uav_camera_npu"})
    assert "uav_camera_cpu is not in the pipeline server's config.json" in str(info.value)
    assert "config-pymavlink-realsense.json" in str(info.value)
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "detection": {"device": "cpu"}}, pipelines={"uav_object_detection_npu"})
    assert "config-pymavlink-realsense.json" not in str(info.value)


def test_pipeline_names_are_read_from_the_server_config(tmp_path):
    f = tmp_path / "config.json"
    f.write_text('{"config": {"pipelines": [{"name": "x"}, {"name": "y"}]}}')
    assert cc.load_pipeline_names(str(f)) == {"x", "y"}
    assert cc.load_pipeline_names(str(tmp_path / "missing.json")) is None
    f.write_text("not json")
    assert cc.load_pipeline_names(str(f)) is None


# ── what the server would say ─────────────────────────────────────────────────

SOURCES = [("video", "pymavlink", {}), ("device", "realsense", {"device": "/dev/video0"})]


@pytest.mark.parametrize("source,config,extra", SOURCES, ids=[s[0] for s in SOURCES])
@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_every_request_is_accepted_by_the_pipeline_schema(source, config, extra, det, vlm):
    """The parser's output must satisfy the schema of the pipeline it selects (DLSPS rejects it otherwise)."""
    camera = {"id": "front_camera", **extra, "detection": {"device": det}}
    if vlm:
        camera["captioning"] = caption(vlm, prompt="What's in view? Yes - cars, people.")
    result = plan(camera)[0]
    pipelines = {p["name"]: p for p in va.pipeline_config(va.CONFIG_FILES[config])}
    if result.pipeline not in pipelines:
        pytest.skip(f"{result.pipeline} is not in {config} (the parser reports this to the user)")
    props = pipelines[result.pipeline]["parameters"]["properties"]
    unknown = set(result.request["parameters"]) - set(props)
    assert not unknown, f"parameters the pipeline does not declare (DLSPS 2.0 ignores them): {sorted(unknown)}"
    for name, value in result.request["parameters"].items():
        spec = props[name]
        values = value if isinstance(value, list) else [value]
        pattern = spec["items"].get("pattern") if spec.get("type") == "array" else spec.get("pattern")
        for item in values:
            if pattern:
                assert re.match(pattern, str(item)), f"{name}={item!r} vs {pattern}"
        if spec.get("type") == "array":
            assert isinstance(value, list) and spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value))
        if spec.get("type") in ("integer", "number"):
            assert spec["minimum"] <= value <= spec.get("maximum", value), f"{name}={value}"
        assert spec.get("element"), f"{name} has no target element: DLSPS 2.0 would ignore it"