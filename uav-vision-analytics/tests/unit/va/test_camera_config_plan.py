# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The start requests built from the cameras file (the only thing the manager sends to DLSPS)."""

import itertools
import os
import re
from functools import lru_cache

import pytest

from lib import va

cc = va.camera_config()
DEVICES = ("cpu", "gpu", "npu")
VLMS = (None, "cpu", "gpu")
RES = "/home/pipeline-server/resources"


@pytest.fixture(autouse=True)
def _uav_id(monkeypatch):
    """The RTSP sources depend on UAV_ID; pin it so the host environment does not leak in."""
    monkeypatch.setenv("UAV_ID", "uav-1")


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
    for rel in (
        "videos/uav_sample_front.avi",
        "videos/uav_sample_back.avi",
        "models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
        "models/other/o.xml",
        "ov_models/gpu/InternVL2-1B/openvino_language_model.xml",
        "ov_models/cpu/InternVL2-1B/openvino_language_model.xml",
    ):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    return str(tmp_path)


# ── which pipeline ────────────────────────────────────────────────────────────

SOURCES = {"video": {}, "device": {"device": "/dev/video0"}, "rtsp": {"rtsp": "rtsp://h:8554/{uav_id}/nadir"}}
PREFIX = {"video": "uav_object_detection", "device": "uav_camera", "rtsp": "uav_object_detection"}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_each_source_and_device_pair_selects_the_documented_pipeline(source, det, vlm):
    camera = {"id": "a", **SOURCES[source], "detection": {"device": det}, **({"captioning": caption(vlm)} if vlm else {})}
    assert plan(camera)[0].pipeline == f"{PREFIX[source]}_{det}" + (f"_{vlm}" if vlm else "")


def test_the_captioning_device_is_ignored_while_captions_are_off():
    assert plan({"id": "a", "detection": {"device": "cpu"}, "captioning": {"enabled": False, "device": "cpu"}})[0].pipeline == "uav_object_detection_cpu"


def test_disabled_cameras_are_left_out_and_order_is_kept():
    result = plan({"id": "c"}, {"id": "b", "enabled": False}, {"id": "a", "rtsp_path": "zzz"})
    assert [p.camera_id for p in result] == ["c", "a"]


def test_a_file_with_every_camera_disabled_plans_nothing():
    assert plan({"id": "a", "enabled": False}) == []


# ── parameters ────────────────────────────────────────────────────────────────


def test_video_parameter_and_absolute_model_path():
    params = request_of({"id": "a", "video": "uav_sample_back.avi", "detection": {"model": "other/o.xml"}})["parameters"]
    assert params["video"] == "uav_sample_back.avi"
    assert params["detection_model"] == f"{RES}/models/other/o.xml"
    assert not {"device", "rtsp_url"} & set(params)


def test_the_resources_folder_prefixes_every_model_path():
    params = request_of({"id": "a", "captioning": caption("cpu")}, resources_dir="/srv/res")["parameters"]
    assert params["detection_model"].startswith("/srv/res/models/") and params["captioner_model_path"] == "/srv/res/ov_models/cpu/InternVL2-1B"


def test_live_camera_parameters_and_defaults():
    params = request_of({"id": "a", "device": "/dev/video4"})["parameters"]
    assert params["device"] == "/dev/video4"
    assert (params["camera_width"], params["camera_height"], params["camera_fps"]) == (1280, 720, 30)
    assert not {"video", "rtsp_url"} & set(params)
    params = request_of({"id": "a", "device": "/dev/video4", "width": 640, "height": 480, "fps": 15})["parameters"]
    assert (params["camera_width"], params["camera_height"], params["camera_fps"]) == (640, 480, 15)


def test_rtsp_source_parameters_with_the_uav_id_filled_in(monkeypatch):
    monkeypatch.setenv("UAV_ID", "uav_7")
    result = plan({"id": "a", "rtsp": "rtsp://h:8554/{uav_id}/nadir/{uav_id}"})[0]
    assert result.request["parameters"]["rtsp_url"] == result.source_url == "rtsp://h:8554/uav_7/nadir/uav_7"
    assert not {"video", "device"} & set(result.request["parameters"])
    assert result.summary.startswith("rtsp://h:8554/uav_7/nadir/uav_7: ")


def test_only_rtsp_cameras_have_a_source_to_probe():
    assert [p.source_url for p in plan({"id": "a"}, {"id": "b", "device": "/dev/video0"})] == [None, None]


@pytest.mark.parametrize("value", ["uav-1", "UAV_2", "x" * 32])
def test_a_good_uav_id(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    assert cc.uav_id() == value


def test_uav_id_defaults_to_uav_1(monkeypatch):
    monkeypatch.delenv("UAV_ID")
    assert cc.uav_id() == "uav-1"


@pytest.mark.parametrize("value", ["", "a b", "x" * 33, "a/b", "a:b"])
def test_a_bad_uav_id_is_refused_when_an_rtsp_camera_needs_it(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    with pytest.raises(cc.ConfigError, match="UAV_ID"):
        plan({"id": "a", "rtsp": "rtsp://h/{uav_id}/x"})
    assert plan({"id": "a"}), "a file without RTSP cameras does not depend on UAV_ID"


def test_overlay_label_names_the_camera_and_devices():
    assert request_of({"id": "front_camera", "detection": {"device": "npu"}})["parameters"]["overlay_label"] == "front-camera-NPU"
    label = request_of({"id": "front_camera", "detection": {"device": "gpu"}, "captioning": caption("cpu")})["parameters"]["overlay_label"]
    assert label == "front-camera-GPU-CPU-Caption"


def test_the_longest_camera_id_still_gives_a_label_the_pipeline_accepts():
    label = request_of({"id": "x" * 32, "detection": {"device": "npu"}, "captioning": caption("gpu")})["parameters"]["overlay_label"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,48}", label), label


# ── shared model instances ────────────────────────────────────────────────────


def _inst(*cameras, key="detection_instance_id"):
    return [p.request["parameters"][key] for p in plan(*cameras)]


@pytest.mark.parametrize("model", ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "a/./m.xml", "a//m.xml"])
def test_cameras_with_the_same_device_and_model_file_share_one_loaded_model(model):
    a, b = _inst({"id": "a", "detection": {"model": model}}, {"id": "b", "detection": {"model": os.path.normpath(model)}})
    assert a == b


def test_a_different_device_or_model_gets_its_own_instance():
    ids = _inst(
        {"id": "a"},
        {"id": "b", "detection": {"device": "gpu"}},
        {"id": "c", "detection": {"model": "other/yolo11s.xml"}},
        {"id": "d", "detection": {"model": "else/yolo11s.xml"}},
    )
    assert len(set(ids)) == 4, "same file name in two folders must not share a model"


def test_instance_ids_satisfy_the_schema_pattern():
    ids = _inst({"id": "a", "captioning": caption()}, {"id": "b", "detection": {"model": "Weird-Name.v2/Model.xml"}, "captioning": caption(model="My.VLM-2")})
    ids += _inst({"id": "a", "captioning": caption()}, {"id": "b", "captioning": caption(model="My.VLM-2")}, key="captioner_instance_id")
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids), ids


def test_cameras_with_the_same_vlm_share_it_unless_the_device_or_caption_length_differs():
    def cam(i, **kw):
        return {"id": i, "captioning": caption(**kw)}

    ids = _inst(cam("a"), cam("b"), cam("c", max_new_tokens=70), cam("d", device="cpu"), key="captioner_instance_id")
    assert ids[0] == ids[1] and len(set(ids)) == 3


@pytest.mark.parametrize("other", ["InternVL2_1B", "internvl2-1b", "InternVL2.1B"])
def test_different_vlm_folders_never_share_a_loaded_model(other):
    ids = _inst({"id": "a", "captioning": caption(model="InternVL2-1B")}, {"id": "b", "captioning": caption(model=other)}, key="captioner_instance_id")
    assert ids[0] != ids[1]


# ── captions ──────────────────────────────────────────────────────────────────


def test_captioning_parameters():
    result = plan({"id": "front_camera", "captioning": caption("gpu", model="gemma-4-E4B-it-int8-ov", prompt="Count the cars.", max_new_tokens=70)})[0]
    p = result.request["parameters"]
    assert p["captioner_model_path"] == f"{RES}/ov_models/gpu/gemma-4-E4B-it-int8-ov"
    assert p["captioner_prompt"] == "Count the cars." and p["captioner_max_new_tokens"] == 70
    assert p["mqtt_topic"] == "uav/caption/front_camera" == result.mqtt_topic


def test_caption_topic_can_be_chosen():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/custom", "captioning": caption()})[0]
    assert result.request["parameters"]["mqtt_topic"] == result.mqtt_topic == "uav/caption/custom"


def test_without_captions_no_captioner_parameter_is_sent():
    result = plan({"id": "a", "mqtt_topic": "uav/caption/ignored"})[0]
    assert result.mqtt_topic is None
    assert not [k for k in result.request["parameters"] if k.startswith("captioner_") or k == "mqtt_topic"]


# ── destination ───────────────────────────────────────────────────────────────


def test_destination_is_an_h264_rtsp_stream_with_keyframes_and_thickness():
    frame = request_of({"id": "front_camera"}, thickness="4")["destination"]["frame"]
    assert frame == {"type": "rtsp", "path": "uav-front-camera", "encoding": "h264", "encode-gop-size": 15, "overlay-properties": {"thickness": "4"}}
    assert cc.H264_GOP_SIZE == 15


def test_the_default_thickness_is_6():
    assert request_of({"id": "a"})["destination"]["frame"]["overlay-properties"] == {"thickness": "6"}


def test_stream_path_can_be_chosen():
    result = plan({"id": "a", "rtsp_path": "my-stream"})[0]
    assert result.rtsp_path == result.request["destination"]["frame"]["path"] == "my-stream"


def test_overlay_flag_reaches_the_request_only_when_false():
    assert "overlay" not in request_of({"id": "a"})["destination"]["frame"]
    result = plan({"id": "a", "overlay": False})[0]
    assert result.request["destination"]["frame"]["overlay"] is False and result.overlay is False


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_the_request_body_has_only_destination_frame_and_parameters(source, det, vlm):
    """DLSPS validates destination.metadata.path against its own folder, so the application never sends one."""
    camera = {"id": "a", **SOURCES[source], "detection": {"device": det}, **({"captioning": caption(vlm)} if vlm else {})}
    request = request_of(camera)
    assert set(request) == {"destination", "parameters"} and set(request["destination"]) == {"frame"}


def test_summary_line_mentions_source_and_devices():
    text = plan({"id": "a", "detection": {"device": "npu"}, "captioning": caption("gpu")})[0].summary
    assert text == "uav_sample_front.avi: NPU yolo11s.xml + GPU InternVL2-1B"
    assert plan({"id": "a", "device": "/dev/video2"})[0].summary == "/dev/video2: NPU yolo11s.xml (no captions)"


# ── files and server pipelines ────────────────────────────────────────────────


def test_a_complete_resources_folder_is_accepted(resources):
    assert plan({"id": "a", "captioning": caption("gpu")}, resources_dir=resources, check_files=True)


def test_missing_files_are_all_reported(tmp_path):
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "captioning": caption("gpu")}, {"id": "b", "video": "b.avi"}, resources_dir=str(tmp_path), check_files=True)
    lines = str(info.value).splitlines()
    assert [line.split(":")[0] for line in lines] == ["cameras[a]"] * 3 + ["cameras[b]"] * 2
    assert "video not found" in lines[0] and "detection model not found" in lines[1] and "captioning model not found" in lines[2]


def test_an_rtsp_camera_needs_no_video_file(resources):
    assert plan({"id": "a", "rtsp": "rtsp://h/x"}, resources_dir=resources, check_files=True)


def test_missing_vlm_for_the_chosen_device_only(resources):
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
    assert left_out == ["cameras[cam]: camera device /dev/video9 not found"]
    with pytest.raises(cc.ConfigError, match="not found"):
        plan({"id": "a"}, {"id": "cam", "device": "/dev/video9"}, resources_dir=resources, check_files=True)


def test_a_live_camera_that_is_there_is_planned(monkeypatch, resources):
    monkeypatch.setattr(cc, "_device_problem", lambda device: None)
    left_out = []
    assert [p.camera_id for p in plan({"id": "cam", "device": "/dev/video9"}, resources_dir=resources, check_files=True, unavailable=left_out)] == ["cam"]
    assert left_out == []


def test_device_nodes_are_checked_without_hardware(tmp_path):
    """/dev/null is a character device on every host, like a camera node; a folder or a missing path is not."""
    assert cc._device_problem("/dev/null") is None
    assert "not found" in cc._device_problem(str(tmp_path / "nope"))
    assert "not a camera device" in cc._device_problem(str(tmp_path))


def test_a_pipeline_the_server_does_not_have_is_an_error_with_a_hint():
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "device": "/dev/video0", "detection": {"device": "cpu"}}, pipelines={"uav_camera_npu"})
    assert "uav_camera_cpu is not in the pipeline server's config.json" in str(info.value)
    assert "config-pymavlink-realsense.json" in str(info.value)
    with pytest.raises(cc.ConfigError) as info:
        plan({"id": "a", "detection": {"device": "cpu"}}, pipelines={"uav_object_detection_npu"})
    assert "config-pymavlink-realsense.json" not in str(info.value)


def test_a_disabled_camera_needs_no_pipeline():
    assert plan({"id": "a", "detection": {"device": "cpu"}}, {"id": "b", "enabled": False}, pipelines={"uav_object_detection_cpu"})


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"config": {"pipelines": [{"name": "x"}, {"name": "y"}]}}', {"x", "y"}),
        ('{"config": {"pipelines": []}}', set()),
        ("not json", None),
        ('{"config": {}}', None),
        ('{"config": {"pipelines": [{"nom": "x"}]}}', None),
        ("[]", None),
    ],
    ids=["names", "empty", "not-json", "no-pipelines", "no-name", "not-a-mapping"],
)
def test_pipeline_names_are_read_from_the_server_config(tmp_path, text, expected):
    f = tmp_path / "config.json"
    f.write_text(text)
    assert cc.load_pipeline_names(str(f)) == expected


def test_a_missing_server_config_disables_the_pipeline_check(tmp_path):
    assert cc.load_pipeline_names(str(tmp_path / "missing.json")) is None


# ── what the server would say ─────────────────────────────────────────────────

CONFIG_OF = {"video": "config-pymavlink", "device": "config-pymavlink-realsense", "rtsp": "config-uavsdk"}


@lru_cache(maxsize=None)
def _pipeline_schemas(config: str) -> dict:
    return {p["name"]: p["parameters"] for p in va.pipeline_config(config)}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("det,vlm", list(itertools.product(DEVICES, VLMS)))
def test_every_request_is_accepted_by_the_pipeline_schema(source, det, vlm):
    """The parser's output satisfies the schema of the pipeline it selects (DLSPS answers 400 otherwise); the 32-character id is the longest allowed."""
    camera = {"id": "c" + "x" * 31, **SOURCES[source], "detection": {"device": det}}
    if vlm:
        camera["captioning"] = caption(vlm, prompt="What's in view? Yes - cars, people.", max_new_tokens=4096)
    result = plan(camera)[0]
    schemas = _pipeline_schemas(CONFIG_OF[source])
    assert result.pipeline in schemas, f"{result.pipeline} is not in {CONFIG_OF[source]}.json"
    schema = schemas[result.pipeline]
    props, params = schema["properties"], result.request["parameters"]
    assert not set(params) - set(props), f"parameters the pipeline does not declare: {sorted(set(params) - set(props))}"
    assert not set(schema.get("required", ())) - set(params), "a required parameter is missing"
    for name, value in params.items():
        spec = props[name]
        assert isinstance(value, {"string": str, "integer": int}[spec["type"]]), f"{name}={value!r} is not {spec['type']}"
        if "pattern" in spec:
            assert re.search(spec["pattern"], value), f"{name}={value!r} vs {spec['pattern']}"
        if spec["type"] == "integer":
            assert spec.get("minimum", value) <= value <= spec.get("maximum", value), f"{name}={value}"
