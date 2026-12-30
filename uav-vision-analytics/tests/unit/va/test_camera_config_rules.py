# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every rule of the camera configuration, so a typo in the cameras file is caught with a clear message."""

import json

import pytest

from lib import va

cc = va.camera_config()


def cam(**kw):
    kw.setdefault("id", "front_camera")
    return cc.Camera(**kw)


def errors(data):
    with pytest.raises(cc.ConfigError) as info:
        cc.parse_config(data)
    return str(info.value)


def one(**kw):
    kw.setdefault("id", "a")
    return {"cameras": [kw]}


# ── ids and sources ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["a", "front_camera", "a1_b2", "x" * 32, "cam_1"])
def test_valid_camera_ids(value):
    assert cam(id=value).id == value


@pytest.mark.parametrize("value", ["", "Front", "1a", "a-b", "a b", "x" * 33, "_a", "a.b", "é"])
def test_invalid_camera_ids(value):
    assert "cameras.0.id" in errors(one(id=value))


@pytest.mark.parametrize("value", ["uav_sample_front.avi", "a.mp4", "b-c_d.mkv", "clip.ts", "x.y.avi"])
def test_valid_video_names(value):
    assert cam(video=value).video == value


@pytest.mark.parametrize("value", ["a.mov", "dir/a.avi", "a b.avi", ".avi", "a.avi;rm", "../a.avi", "a", "clip.AVI"])
def test_invalid_video_names(value):
    assert "cameras.0.video" in errors(one(video=value))


def test_a_camera_without_a_source_uses_the_sample_video():
    assert cam().video == "uav_sample_front.avi"
    assert cam(video=None).video == "uav_sample_front.avi"


@pytest.mark.parametrize(
    "sources",
    [
        {"video": "a.avi", "device": "/dev/video0"},
        {"video": "a.avi", "rtsp": "rtsp://h/x"},
        {"device": "/dev/video0", "rtsp": "rtsp://h/x"},
        {"video": "a.avi", "device": "/dev/video0", "rtsp": "rtsp://h/x"},
    ],
    ids=["video+device", "video+rtsp", "device+rtsp", "all"],
)
def test_only_one_source_per_camera(sources):
    assert "set only one of" in errors(one(**sources))


@pytest.mark.parametrize("source", [{}, {"video": "a.avi"}, {"rtsp": "rtsp://h/x"}], ids=["default", "video", "rtsp"])
@pytest.mark.parametrize("field,value", [("width", 1280), ("height", 720), ("fps", 30)])
def test_camera_size_and_rate_need_a_live_camera(source, field, value):
    assert "apply to a live camera" in errors(one(**source, **{field: value}))


@pytest.mark.parametrize(
    "device", ["/dev/video0", "/dev/video12", "/dev/v4l/by-id/usb-Intel_RealSense-video-index0", "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0"]
)
def test_valid_devices(device):
    assert cam(device=device).device == device


@pytest.mark.parametrize("device", ["/dev/null", "/dev/video", "/dev/video1234", "/etc/passwd", "video0", "/dev/v4l/by-id/a b", "/dev/v4l/by-id/../x"])
def test_invalid_devices(device):
    assert "cameras.0.device" in errors(one(device=device))


@pytest.mark.parametrize("field,low,high", [("width", 16, 7680), ("height", 16, 4320), ("fps", 1, 120)])
def test_live_camera_limits(field, low, high):
    assert getattr(cam(device="/dev/video0", **{field: low}), field) == low
    assert getattr(cam(device="/dev/video0", **{field: high}), field) == high
    for bad in (low - 1, high + 1):
        assert f"cameras.0.{field}" in errors(one(device="/dev/video0", **{field: bad}))


@pytest.mark.parametrize(
    "url",
    [
        "rtsp://host.docker.internal:8554/{uav_id}/nadir",
        "rtsp://10.0.0.5/live",
        "rtsp://cam-1.local:554/a/b_c.d-e",
        "rtsp://h/{uav_id}/{uav_id}",
    ],
)
def test_valid_rtsp_sources(url):
    assert cam(rtsp=url).rtsp == url


@pytest.mark.parametrize(
    "url",
    [
        "http://h/x",
        "rtsp://user:pw@h/x",
        "rtsp://h",
        "rtsp://h/",
        "rtsp://h:123456/x",
        "rtsp://h/x y",
        "rtsp://h/{other}",
        "rtsp://h/{uav_id",
        "rtsp://h/uav_id}",
        "rtsp://h/{}",
        "rtsp://{uav_id}/x",
        "rtsp://h/x?token=1",
    ],
)
def test_invalid_rtsp_sources(url):
    assert "cameras.0.rtsp" in errors(one(rtsp=url))


# ── detection and captioning ──────────────────────────────────────────────────


@pytest.mark.parametrize("device", ["cpu", "gpu", "npu"])
def test_detection_devices(device):
    assert cc.Detection(device=device).device == device


@pytest.mark.parametrize("device", ["tpu", "CPU", "", "gpu0"])
def test_invalid_detection_devices(device):
    assert "detection.device" in errors(one(detection={"device": device}))


@pytest.mark.parametrize("model", ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "m.xml", "a/b/c.xml", "my_model-1.xml"])
def test_valid_detection_models(model):
    assert cc.Detection(model=model).model == model


@pytest.mark.parametrize("model", ["/abs/m.xml", "../m.xml", "a/../b.xml", "a/..", "m.bin", "a b.xml", "a;b.xml", "m.xml.bak", ""])
def test_invalid_detection_models(model):
    assert "detection.model" in errors(one(detection={"model": model}))


@pytest.mark.parametrize("device,ok", [("cpu", True), ("gpu", True), ("npu", False), ("GPU", False)])
def test_the_vlm_runs_on_cpu_or_gpu_only(device, ok):
    if ok:
        assert cc.Captioning(device=device).device == device
    else:
        assert "captioning.device" in errors(one(captioning={"device": device}))


@pytest.mark.parametrize("tokens,ok", [(1, True), (50, True), (4096, True), (0, False), (4097, False), (-1, False), ("many", False), (1.5, False)])
def test_caption_length_limits(tokens, ok):
    if ok:
        assert cc.Captioning(max_new_tokens=tokens).max_new_tokens == tokens
    else:
        assert "captioning.max_new_tokens" in errors(one(captioning={"max_new_tokens": tokens}))


@pytest.mark.parametrize(
    "name,ok",
    [
        ("InternVL2-1B", True),
        ("gemma-4-E4B-it-int8-ov", True),
        ("a.b_c", True),
        ("..", False),
        (".", False),
        ("a b", False),
        ("a/b", False),
        ("a;b", False),
        ("", False),
    ],
)
def test_vlm_folder_names(name, ok):
    if ok:
        assert cc.Captioning(model=name).model == name
    else:
        assert "captioning.model" in errors(one(captioning={"model": name}))


@pytest.mark.parametrize(
    "prompt,ok",
    [
        ("Describe what you see in the scene.", True),
        ("What's there? Yes, here - ok.", True),
        ("Count 3 cars", True),
        ('say "hi"', False),
        ("a;b", False),
        ("$(id)", False),
        ("line\nbreak", False),
        ("back`tick", False),
        ("{parameters[x]}", False),
        ("", False),
    ],
)
def test_prompt_characters(prompt, ok):
    if ok:
        assert cc.Captioning(prompt=prompt).prompt == prompt
    else:
        assert "captioning.prompt" in errors(one(captioning={"prompt": prompt}))


@pytest.mark.parametrize(
    "path,ok", [("uav-front", True), ("a_b-1", True), ("x" * 48, True), ("x" * 49, False), ("", False), ("a b", False), ("a/b", False), ("a.b", False)]
)
def test_rtsp_path_rule(path, ok):
    if ok:
        assert cam(rtsp_path=path).rtsp_path == path
    else:
        assert "cameras.0.rtsp_path" in errors(one(rtsp_path=path))


@pytest.mark.parametrize(
    "topic,ok",
    [
        ("uav/caption/front", True),
        ("uav/caption/a_b-1", True),
        ("uav/caption/" + "x" * 48, True),
        ("uav/caption/" + "x" * 49, False),
        ("uav/caption/", False),
        ("uav/other/x", False),
        ("uav/caption/a/b", False),
        ("uav/caption/+", False),
        ("caption/x", False),
        ("#", False),
    ],
)
def test_mqtt_topic_rule(topic, ok):
    if ok:
        assert cam(mqtt_topic=topic).mqtt_topic == topic
    else:
        assert "cameras.0.mqtt_topic" in errors(one(mqtt_topic=topic))


@pytest.mark.parametrize(
    "camera,field",
    [
        ({"id": "a\n"}, "id"),
        ({"video": "a.avi\n"}, "video"),
        ({"rtsp": "rtsp://h/x\n"}, "rtsp"),
        ({"rtsp_path": "uav-a\n"}, "rtsp_path"),
        ({"captioning": {"prompt": "Describe the scene.\n"}}, "captioning.prompt"),
    ],
    ids=["id", "video", "rtsp", "rtsp_path", "prompt"],
)
def test_a_trailing_newline_is_refused(camera, field):
    """A YAML block scalar (`prompt: >`) ends with a newline; it must not reach a pipeline parameter."""
    assert f"cameras.0.{field}" in errors(one(**{"id": "a", **camera}))


@pytest.mark.parametrize("camera", [{"detection": {"model": "yolo..v2/m.xml"}}, {"captioning": {"model": "..."}}], ids=["detection", "vlm"])
def test_a_model_path_the_pipeline_schema_refuses_is_refused_by_check(camera):
    """`make check-cameras` refuses a model path that the pipeline schema would refuse at arming."""
    with pytest.raises(cc.ConfigError):
        cc.parse_config(one(**camera))


# ── whole file ────────────────────────────────────────────────────────────────


def test_defaults():
    c = cam()
    assert (c.enabled, c.overlay) == (True, True)
    assert (c.rtsp, c.device, c.width, c.height, c.fps, c.rtsp_path, c.mqtt_topic) == (None,) * 7
    assert c.detection.device == "npu" and c.detection.model == "yolo11s/yolo11s_openvino_model/yolo11s.xml"
    assert c.captioning.enabled is False and c.captioning.device == "gpu" and c.captioning.model == "InternVL2-1B"
    assert c.captioning.max_new_tokens == 50 and c.captioning.prompt == "Describe what you see in the scene."
    assert cc.parse_config({"cameras": [{"id": "a"}]}).version == cc.SCHEMA_VERSION


@pytest.mark.parametrize(
    "data,key",
    [
        (one(captionning={"enabled": True}), "captionning"),
        (one(captioning={"enabld": True}), "enabld"),
        (one(detection={"modle": "m.xml"}), "modle"),
        ({"cameras": [{"id": "a"}], "extra": 1}, "extra"),
    ],
)
def test_a_misspelled_key_is_an_error_not_ignored(data, key):
    message = errors(data)
    assert key in message and "Extra inputs are not permitted" in message


def test_version_must_be_the_supported_one():
    assert cc.parse_config({"version": cc.SCHEMA_VERSION, "cameras": [{"id": "a"}]})
    assert "unsupported version 2" in errors({"version": 2, "cameras": [{"id": "a"}]})


@pytest.mark.parametrize("data", [{}, {"cameras": []}, {"cameras": None}])
def test_at_least_one_camera(data):
    assert "cameras" in errors(data)


@pytest.mark.parametrize("data", [[], "text", 3, None])
def test_the_document_must_be_a_mapping(data):
    with pytest.raises(cc.ConfigError, match="mapping"):
        cc.parse_config(data)


@pytest.mark.parametrize(
    "cameras,message",
    [
        ([{"id": "a"}, {"id": "a"}], "duplicate camera id 'a'"),
        ([{"id": "a_b"}, {"id": "c", "rtsp_path": "uav-a-b"}], "duplicate RTSP path 'uav-a-b'"),
        ([{"id": "a", "rtsp_path": "s"}, {"id": "b", "rtsp_path": "s"}], "duplicate RTSP path 's'"),
        ([{"id": "a", "device": "/dev/video0"}, {"id": "b", "device": "/dev/video0"}], "duplicate camera device '/dev/video0'"),
        ([{"id": "a", "enabled": False}, {"id": "a"}], "duplicate camera id 'a'"),
    ],
    ids=["id", "default-vs-chosen-path", "chosen-paths", "device", "disabled-counts-too"],
)
def test_duplicates_are_refused_and_name_both_cameras(cameras, message):
    text = errors({"cameras": cameras})
    assert message in text and f"'{cameras[0]['id']}' and '{cameras[1]['id']}'" in text


def test_different_sources_do_not_clash():
    config = cc.parse_config({"cameras": [{"id": "a", "device": "/dev/video0"}, {"id": "b", "device": "/dev/video1"}, {"id": "c"}, {"id": "d"}]})
    assert [c.id for c in config.cameras] == ["a", "b", "c", "d"]


def test_every_problem_is_listed_not_only_the_first():
    message = errors({"cameras": [{"id": "A", "video": "x.mov", "detection": {"device": "tpu"}}]})
    assert {line.split(":")[0] for line in message.splitlines()} == {"cameras.0.id", "cameras.0.video", "cameras.0.detection.device"}


def test_error_lines_say_where_the_problem_is_without_pydantic_noise():
    assert errors({"cameras": [{"id": "a", "overlay": "maybe"}]}).startswith("cameras.0.overlay: ")
    assert "Value error" not in errors(one(id="A"))


# ── loading ───────────────────────────────────────────────────────────────────


def test_load_a_yaml_file(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("version: 1\ncameras:\n  - id: a\n    overlay: false\n")
    assert cc.load_config(str(f)).cameras[0].overlay is False


def test_a_json_file_loads_too(tmp_path):
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"cameras": [{"id": "a"}]}))
    assert cc.load_config(str(f)).cameras[0].id == "a"


@pytest.mark.parametrize("name", ["nope.yaml", "."], ids=["missing", "directory"])
def test_a_file_that_cannot_be_read(tmp_path, name):
    with pytest.raises(cc.ConfigError, match="cannot read"):
        cc.load_config(str(tmp_path / name))


@pytest.mark.parametrize("text,message", [("cameras: [unclosed\n", "not valid YAML"), ("", "mapping"), ("- a\n- b\n", "mapping")])
def test_broken_or_empty_yaml(tmp_path, text, message):
    f = tmp_path / "c.yaml"
    f.write_text(text)
    with pytest.raises(cc.ConfigError, match=message):
        cc.load_config(str(f))


def test_a_file_that_is_not_utf8_is_a_config_error(tmp_path):
    """A file saved as Latin-1 gives a ConfigError (which the manager reports), not a traceback."""
    f = tmp_path / "c.yaml"
    f.write_bytes(b"cameras:\n  - id: a\n    captioning: {prompt: caf\xe9}\n")
    with pytest.raises(cc.ConfigError):
        cc.load_config(str(f))


def test_json_schema_describes_a_camera_for_forms():
    schema = cc.json_schema()
    assert schema["additionalProperties"] is False
    camera = schema["$defs"]["Camera"]["properties"]
    assert {"id", "enabled", "video", "rtsp", "device", "width", "height", "fps", "detection", "captioning", "overlay", "rtsp_path", "mqtt_topic"} == set(
        camera
    )
    assert {"Detection", "Captioning"} <= set(schema["$defs"])
    json.dumps(schema)
