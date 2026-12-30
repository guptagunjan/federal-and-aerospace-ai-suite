# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""CU-40..: modify-pipelines guide: edits made on a COPY of config-pymavlink.json (the shipped file is never touched)."""
import copy
import json
import re

import pytest

from lib import repo, va

cc = va.camera_config()
SHIPPED = repo.VA / "configs/config-pymavlink.json"
GUIDE = repo.guide("modify-pipelines.md", "uav-vision-analytics")
ELEMENT = re.compile(r"\bname=([A-Za-z0-9_]+)\b")
INLINE = re.compile(r"\{\{\s*parameters\.([A-Za-z_]+)\s*\}\}")


@pytest.fixture
def config(tmp_path):
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return data, path


def save(data, path):
    path.write_text(json.dumps(data), encoding="utf-8")


def by_name(data, name):
    return next(p for p in data["config"]["pipelines"] if p["name"] == name)


def placeholder_problems(pipeline):
    """Parameters that reach nothing: neither `{{ parameters.<name> }}` in the string nor an element named in it
    (DLSPS 2.0 would silently ignore them)."""
    named = set(ELEMENT.findall(pipeline["pipeline"]))
    inline = set(INLINE.findall(pipeline["pipeline"]))
    problems = []
    for prop, spec in pipeline["parameters"]["properties"].items():
        element = spec.get("element")
        if element is None:
            if prop not in inline:
                problems.append(prop)
            continue
        for target in (element if isinstance(element, list) else [element]):
            if not target or target.get("name") not in named:
                problems.append(prop)
    return sorted(set(problems))


def test_the_shipped_file_has_no_parameter_without_a_named_element():
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    assert {p["name"]: placeholder_problems(p) for p in data["config"]["pipelines"] if placeholder_problems(p)} == {}


def test_the_guide_s_example_entry_has_the_fields_of_the_shipped_entries():
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    for field in ("name", "source", "queue_maxsize", "pipeline", "parameters", "auto_start"):
        assert all(field in p for p in data["config"]["pipelines"]), field
    assert all(p["auto_start"] is False and p["source"] == "gstreamer" for p in data["config"]["pipelines"])
    assert re.search(r"\| `auto_start` \| Always `false`", GUIDE.read_text(encoding="utf-8"))


def test_the_parameters_the_guide_lists_for_each_family_are_the_shipped_ones():
    text = GUIDE.read_text(encoding="utf-8")
    section = text[text.index("## The parameters schema"):text.index("## Add a pipeline")]
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    det = set(by_name(data, "uav_object_detection_cpu")["parameters"]["properties"])
    vlm = set(by_name(data, "uav_object_detection_cpu_cpu")["parameters"]["properties"])
    cam = set(by_name(data, "uav_camera_npu")["parameters"]["properties"])
    for name in det | (vlm - det) | (cam - det):
        assert f"`{name}`" in section, f"the guide's parameter table does not name {name}"
    assert vlm - det == {"captioner_model_path", "captioner_instance_id", "captioner_prompt", "captioner_max_new_tokens", "mqtt_topic", "mqtt_address"}
    assert cam - det == {"device", "camera_width", "camera_height", "camera_fps"} and "video" not in cam


def test_changing_an_element_property_keeps_the_file_loadable_and_the_placeholders_valid(config):
    data, path = config
    pipeline = by_name(data, "uav_object_detection_cpu")
    pipeline["pipeline"] = pipeline["pipeline"].replace("threshold=0.4", "threshold=0.25").replace("inference-interval=1", "inference-interval=2")
    save(data, path)
    names = cc.load_pipeline_names(str(path))
    assert "uav_object_detection_cpu" in names
    edited = by_name(json.loads(path.read_text()), "uav_object_detection_cpu")
    assert "threshold=0.25" in edited["pipeline"] and placeholder_problems(edited) == []


def test_the_documented_tuning_properties_exist_in_the_shipped_strings():
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    cpu = by_name(data, "uav_object_detection_cpu")["pipeline"]
    assert "threshold=0.4" in cpu and "inference-interval=1" in cpu and 'ie-config="CPU_THROUGHPUT_STREAMS=2"' in cpu
    assert "videorate drop-only=true ! video/x-raw,framerate=1/5" in by_name(data, "uav_object_detection_cpu_cpu")["pipeline"]


def test_a_parameter_added_as_in_the_guide_points_at_a_named_element(config):
    data, path = config
    pipeline = by_name(data, "uav_object_detection_cpu")
    pipeline["parameters"]["properties"]["detection_threshold"] = {
        "type": "string", "pattern": r"^0\.[0-9]{1,2}$", "default": "0.4", "element": {"name": "detection", "property": "threshold"}}
    assert placeholder_problems(pipeline) == []


def test_a_parameter_that_points_at_an_element_the_string_does_not_name_is_detected(config):
    data, _ = config
    pipeline = by_name(data, "uav_object_detection_cpu")
    pipeline["parameters"]["properties"]["oops"] = {"type": "string", "pattern": "^x$", "default": "x", "element": {"name": "nothing", "property": "p"}}
    assert placeholder_problems(pipeline) == ["oops"]


def test_a_new_pipeline_that_follows_the_naming_convention_is_selected_without_code_changes(config):
    data, path = config
    new = copy.deepcopy(by_name(data, "uav_object_detection_cpu"))
    new["name"] = "uav_camera_cpu"                       # live camera, CPU, no captions
    data["config"]["pipelines"].append(new)
    save(data, path)
    names = cc.load_pipeline_names(str(path))
    camera = cc.parse_config({"cameras": [{"id": "a", "device": "/dev/video0", "detection": {"device": "cpu"}}]})
    plans = cc.build_plan(camera, check_files=False, pipelines=names)
    assert plans[0].pipeline == "uav_camera_cpu"


def test_check_cameras_names_a_camera_whose_pipeline_is_missing(config):
    data, path = config
    data["config"]["pipelines"] = [p for p in data["config"]["pipelines"] if p["name"] != "uav_object_detection_gpu"]
    save(data, path)
    camera = cc.parse_config({"cameras": [{"id": "front", "detection": {"device": "gpu"}}]})
    with pytest.raises(cc.ConfigError) as info:
        cc.build_plan(camera, check_files=False, pipelines=cc.load_pipeline_names(str(path)))
    assert "front" in str(info.value) and "uav_object_detection_gpu" in str(info.value)


def test_a_pipeline_with_a_name_outside_the_convention_is_not_selectable_by_a_camera(config):
    data, path = config
    odd = copy.deepcopy(by_name(data, "uav_object_detection_cpu"))
    odd["name"] = "my_special_pipeline"
    data["config"]["pipelines"].append(odd)
    save(data, path)
    assert "my_special_pipeline" in cc.load_pipeline_names(str(path))
    for device in ("cpu", "gpu", "npu"):
        for captions in (None, "cpu", "gpu"):
            cam = {"id": "a", "detection": {"device": device}, **({"captioning": {"enabled": True, "device": captions}} if captions else {})}
            assert cc.build_plan(cc.parse_config({"cameras": [cam]}), check_files=False)[0].pipeline != "my_special_pipeline"


def test_a_duplicate_pipeline_name_is_a_mistake_the_file_check_can_see(config):
    data, _ = config
    data["config"]["pipelines"].append(copy.deepcopy(by_name(data, "uav_object_detection_cpu")))
    names = [p["name"] for p in data["config"]["pipelines"]]
    assert len(names) != len(set(names))


def test_the_pipeline_names_of_a_missing_or_broken_file_are_not_guessed(tmp_path):
    assert cc.load_pipeline_names(str(tmp_path / "nothing.json")) is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert cc.load_pipeline_names(str(broken)) is None


def test_every_pipeline_string_is_one_line_of_gstreamer_with_balanced_quotes_and_braces():
    data = json.loads(SHIPPED.read_text(encoding="utf-8"))
    for p in data["config"]["pipelines"]:
        gst = p["pipeline"]
        assert gst.count('"') % 2 == 0 and gst.count("{") == gst.count("}") and "\n" not in gst, p["name"]
        assert gst.count("(") == gst.count(")"), p["name"]
