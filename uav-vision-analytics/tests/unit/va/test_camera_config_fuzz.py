# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-13: whatever a user writes in the cameras file, the request sent to DLSPS 2.0 is safe and matches the schema.

DLSPS 2.0 inserts parameter values into the pipeline text as written and does not check them, so camera_config.py is
the only validation: a value that gets through must contain nothing that could add an element, split a property or
reach a file outside resources/.
"""
import json
import random
import re

import pytest

from lib import va

cc = va.camera_config()
PIPELINES = {p["name"]: p["parameters"]["properties"] for key in va.CONFIG_FILES.values() for p in va.pipeline_config(key)}

HOSTILE = ["", " ", "a b", "x ! fakesink", "a;b", "$(id)", "`id`", "a\nb", "a\rb", "../../etc/passwd", "/etc/passwd", "a/../b", "a\\b",
           "'; rm -rf / #", '"quoted"', "名前", "a\u0000b", "{parameters[x]}", "%s", "${HOME}", "a" * 300, "uav/caption/a b", "rtsp://h/x;y",
           "/dev/video0;ls", "yolo.xml ! identity", "a.avi ! identity", "x=y", "a,b", "!", "|", "&", "<", ">", "*", "?", "\t"]
GOOD = {"id": ["front_camera", "a", "cam_1", "x" * 32], "video": ["uav_sample_front.avi", "a.mp4", "b-c_d.mkv", "c.ts"],
        "model": ["yolo11s/yolo11s_openvino_model/yolo11s.xml", "m.xml", "a/b/c.xml"], "prompt": ["Describe what you see.", "Cars, people?", "x"],
        "rtsp_path": ["my-stream", "a_b", "x" * 48], "topic": ["uav/caption/a", "uav/caption/a_b-1"]}
UNSAFE = re.compile(r"[\n\r\x00!;`$|&<>\\{}]|\.\.")


def pick(kind, rnd):
    return rnd.choice(HOSTILE) if rnd.random() < 0.5 else rnd.choice(GOOD[kind])


def random_camera(rnd):
    camera = {"id": pick("id", rnd), "video": pick("video", rnd), "detection": {"device": rnd.choice(["cpu", "gpu", "npu", "tpu"]),
                                                                              "model": pick("model", rnd)}}
    if rnd.random() < 0.6:
        camera["captioning"] = {"enabled": True, "device": rnd.choice(["cpu", "gpu", "npu"]), "prompt": pick("prompt", rnd),
                                "max_new_tokens": rnd.choice([1, 50, 4096, 0, -1, 99999, "9; rm"])}
    if rnd.random() < 0.4:
        camera["rtsp_path"] = pick("rtsp_path", rnd)
    if rnd.random() < 0.4:
        camera["mqtt_topic"] = pick("topic", rnd)
    if rnd.random() < 0.2:
        camera.pop("video")
        camera["device"] = rnd.choice(["/dev/video0", "/dev/video0;ls", "/dev/null", "/dev/v4l/by-id/a b", "/dev/v4l/by-id/ok-1"])
        camera["width"], camera["height"], camera["fps"] = rnd.choice([(640, 480, 15), (0, 0, 0), (99999, 1, 500), (-1, 5, 3)])
    return camera


def flatten(value):
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


@pytest.mark.parametrize("seed", range(8))
def test_whatever_is_written_the_request_is_safe_and_valid(seed):
    rnd = random.Random(seed)
    accepted = 0
    for _ in range(250):
        camera = random_camera(rnd)
        try:
            config = cc.parse_config({"cameras": [camera]})
            plan = cc.build_plan(config, check_files=False)[0]
        except Exception:        # refused: that is the right answer to a bad value
            continue
        accepted += 1
        parameters = plan.request["parameters"]
        for name, value in parameters.items():
            for text in flatten(value):
                body = text[1:-1] if name == "captioner_prompt" and text[:1] == text[-1:] == '"' else text
                if name == "camera_caps":
                    body = body.replace("/", "")
                assert not UNSAFE.search(body.replace("/home/pipeline-server/resources", "")) or name in ("detection_model", "video", "captioner_model_path") and ".." not in body, \
                    f"{name}={text!r} from {json.dumps(camera)}"
            spec = PIPELINES[plan.pipeline].get(name)
            assert spec is not None and spec.get("element"), f"{name} is not a parameter of {plan.pipeline}"
            pattern = spec["items"].get("pattern") if spec.get("type") == "array" else spec.get("pattern")
            for item in (value if isinstance(value, list) else [value]):
                assert not pattern or re.search(pattern, str(item)), f"{name}={item!r} vs {pattern}"
        assert re.fullmatch(r"rtsp://mediamtx:8555/[A-Za-z0-9_-]{1,48}", parameters["rtsp_location"])
        topic = parameters.get("mqtt_topic")
        assert topic is None or re.fullmatch(r"uav/caption/[A-Za-z0-9_-]{1,48}", topic)
    assert accepted >= 3, "the generator never produced a valid camera: the test would prove nothing"


@pytest.mark.parametrize("bad", HOSTILE)
@pytest.mark.parametrize("field", ["id", "video", "model", "prompt", "rtsp_path", "mqtt_topic"])
def test_each_hostile_value_is_refused_in_each_field(field, bad):
    camera = {"id": "cam", "video": "a.avi", "detection": {"device": "cpu"}, "captioning": {"enabled": True, "device": "cpu"}}
    if field == "id":
        camera["id"] = bad
    elif field == "video":
        camera["video"] = bad
    elif field == "model":
        camera["detection"]["model"] = bad
    elif field == "prompt":
        camera["captioning"]["prompt"] = bad
    elif field == "rtsp_path":
        camera["rtsp_path"] = bad
    else:
        camera["mqtt_topic"] = bad
    valid = {"id": bad in GOOD["id"], "video": bad in GOOD["video"], "model": bad in GOOD["model"], "prompt": bool(re.fullmatch(r"[A-Za-z0-9 ,.?'-]+", bad)),
             "rtsp_path": bad in GOOD["rtsp_path"], "mqtt_topic": bad in GOOD["topic"]}[field]
    if valid:
        pytest.skip("a valid value")
    with pytest.raises(Exception):
        cc.build_plan(cc.parse_config({"cameras": [camera]}), check_files=False)
