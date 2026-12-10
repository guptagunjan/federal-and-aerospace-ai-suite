# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-09..12: the DLSPS 2.0 pipeline definitions are well formed, agree with the camera parser, and keep to the 2.0 contract.

DLSPS 2.0 does not template the pipeline string any more: a request parameter replaces one property of one element that is
named in the string (`parameters.properties.<name>.element`), and the value is inserted as written. It does not check the
values against the schema either, so the camera file parser is the only validation (see live/ for what the server accepts)."""
import itertools
import re

import pytest

from lib import repo, va
from lib.each import each

RES = "/home/pipeline-server/resources"
CONFIGS = list(va.CONFIG_FILES)
NAME = re.compile(r"^uav_(object_detection|camera)_(cpu|gpu|npu)(?:_(cpu|gpu))?$")
PLACEHOLDER = re.compile(r"\{parameters\[([A-Za-z_]+)\]\}")


def _pipelines(key):
    return va.pipeline_config(va.CONFIG_FILES[key])


def _cases():
    return [(key, p["name"]) for key in CONFIGS for p in _pipelines(key)]


CASES = _cases()
IDS = [f"{k}:{n}" for k, n in CASES]


def _get(key, name):
    return next(p for p in _pipelines(key) if p["name"] == name)


def _pipeline_names_are_unique_and_follow_the_naming_scheme(key):
    names = [p["name"] for p in _pipelines(key)]
    assert len(names) == len(set(names)), "duplicate pipeline names"
    bad = [n for n in names if not NAME.match(n)]
    assert not bad, f"names outside uav_<object_detection|camera>_<det>[_<vlm>]: {bad}"


def test_pipeline_names_are_unique_and_follow_the_naming_scheme():
    each(CONFIGS, _pipeline_names_are_unique_and_follow_the_naming_scheme)


def _pipeline_entry_shape(key, name):
    p = _get(key, name)
    assert p["source"] == "gstreamer"
    assert p["auto_start"] is False, "pipelines must be started by the manager, not at DLSPS startup"
    assert p["parameters"]["type"] == "object" and p["parameters"]["properties"]
    assert isinstance(p["queue_maxsize"], int) and p["queue_maxsize"] > 0


def test_pipeline_entry_shape():
    each(CASES, _pipeline_entry_shape)


def _elements(spec):
    element = spec.get("element")
    return element if isinstance(element, list) else [element] if element else []


def _no_template_placeholder_is_left_in_a_pipeline(key, name):
    """DLSPS 2.0 would pass `{parameters[x]}` to GStreamer as text."""
    assert not PLACEHOLDER.findall(_get(key, name)["pipeline"])


def test_no_template_placeholder_is_left_in_a_pipeline():
    each(CASES, _no_template_placeholder_is_left_in_a_pipeline)


def _every_parameter_targets_a_named_element_of_the_pipeline(key, name):
    p = _get(key, name)
    problems = []
    for prop, spec in p["parameters"]["properties"].items():
        targets = _elements(spec)
        if not targets:
            problems.append(f"{prop}: no `element` (DLSPS 2.0 ignores the parameter)")
        for target in targets:
            if not target.get("name") or not target.get("property"):
                problems.append(f"{prop}: element needs name and property")
            elif len(re.findall(rf"\bname={re.escape(target['name'])}\b", p["pipeline"])) != 1:
                problems.append(f"{prop}: element name={target['name']} must appear exactly once in the pipeline")
    assert not problems, problems


def test_every_parameter_targets_a_named_element_of_the_pipeline():
    each(CASES, _every_parameter_targets_a_named_element_of_the_pipeline)


def _every_parameter_has_a_default_and_a_type_and_documents_its_values(key, name):
    """The schema is documentation (DLSPS 2.0 does not enforce it): type, default and pattern or bounds say what is valid."""
    weak = []
    for prop, spec in _get(key, name)["parameters"]["properties"].items():
        if "default" not in spec or "type" not in spec:
            weak.append(f"{prop}: needs type and default")
        if spec.get("type") == "string" and "pattern" not in spec:
            weak.append(f"{prop}: string without pattern")
        if spec.get("type") == "array" and "pattern" not in spec.get("items", {}):
            weak.append(f"{prop}: array items without pattern")
        if spec.get("type") in ("integer", "number") and "minimum" not in spec:
            weak.append(f"{prop}: number without minimum")
    assert not weak, weak


def test_every_parameter_has_a_default_and_a_type_and_documents_its_values():
    each(CASES, _every_parameter_has_a_default_and_a_type_and_documents_its_values)


def _defaults_satisfy_their_own_pattern(key, name):
    bad = []
    for prop, spec in _get(key, name)["parameters"]["properties"].items():
        values = spec["default"] if spec.get("type") == "array" else [spec["default"]]
        pattern = spec.get("items", {}).get("pattern") if spec.get("type") == "array" else spec.get("pattern")
        for value in values:
            if pattern and not re.search(pattern, str(value)):
                bad.append(f"{prop}: default {value!r} vs {pattern}")
    assert not bad, bad


def test_defaults_satisfy_their_own_pattern():
    each(CASES, _defaults_satisfy_their_own_pattern)


def _the_pipeline_pushes_its_own_h264_rtsp_stream_with_tunable_encoder(key, name):
    """The 2.0 image's own RTSP chain (config/compat.py, it replaces `appsink name=appsink`) cannot be tuned: software openh264enc at
    128 kbit/s, ignoring `encode-gop-size`, over UDP. So the pipeline ends in its own hardware encoder + rtspclientsink (TCP), whose
    properties are parameters, and has no appsink for the image to replace (a second encoder would follow)."""
    p = _get(key, name)
    gst = p["pipeline"]
    assert re.search(r"videoconvert ! vah264enc name=encoder bitrate=10000 rate-control=cbr ! video/x-h264,profile=constrained-baseline ! h264parse ! rtspclientsink name=rtsp_sink protocols=tcp location=rtsp://mediamtx:8555/[\w-]+$", gst), gst[-200:]
    assert "appsink" not in gst
    props = p["parameters"]["properties"]
    assert _elements(props["rtsp_location"]) == [{"name": "rtsp_sink", "property": "location"}]
    assert _elements(props["gop_size"]) == [{"name": "encoder", "property": "key-int-max"}]
    assert _elements(props["overlay_displ_cfg"]) == [{"name": "watermark", "property": "displ-cfg"}]
    assert "encoder_bitrate" not in props, "the bitrate is baked in (1.0 had no such parameter)"
    assert "key-int-max" not in gst, "vah264enc keeps the first key-int-max it gets, so a baked one would win over gop_size"
    assert "gvawatermark name=watermark" in gst and gst.index("gvawatermark") < gst.index("vah264enc")


def test_the_pipeline_pushes_its_own_h264_rtsp_stream_with_tunable_encoder():
    each(CASES, _the_pipeline_pushes_its_own_h264_rtsp_stream_with_tunable_encoder)


def _the_overlay_runs_after_the_detection_log_and_can_be_switched_off(key, name):
    """The overlay script adds telemetry text and, with {"overlay":false}, removes the boxes: after the log, so the log keeps the detections."""
    p = _get(key, name)
    gst = p["pipeline"]
    assert gst.index("gvametapublish name=destination") < gst.index("name=overlay") < gst.index("gvawatermark")
    assert _elements(p["parameters"]["properties"]["overlay"]) == [{"name": "overlay", "property": "kwarg"}]
    assert "kwarg" not in gst, "a baked kwarg would be a second one once the request sets it"


def test_the_overlay_runs_after_the_detection_log_and_can_be_switched_off():
    each(CASES, _the_overlay_runs_after_the_detection_log_and_can_be_switched_off)


def _devices_in_the_name_are_the_devices_in_the_pipeline(key, name):
    p = _get(key, name)
    kind, det, vlm = NAME.match(name).groups()
    gst = p["pipeline"]
    assert re.findall(r"gvadetect[^!]*?device=(\w+)", gst) == [det.upper()]
    captioners = re.findall(r"gvagenai[^!]*?device=(\w+)", gst)
    assert captioners == ([vlm.upper()] if vlm else [])


def test_devices_in_the_name_are_the_devices_in_the_pipeline():
    each(CASES, _devices_in_the_name_are_the_devices_in_the_pipeline)


def _source_element_matches_the_deployment(key, name):
    gst = _get(key, name)["pipeline"]
    kind = NAME.match(name).group(1)
    if kind == "camera":
        assert gst.startswith("v4l2src name=source ")
    else:
        assert gst.startswith("multifilesrc name=source ") and f"location={RES}/videos/" in gst


def test_source_element_matches_the_deployment():
    each(CASES, _source_element_matches_the_deployment)


def _overlay_script_exists_and_matches_the_deployment(key, name):
    gst = _get(key, name)["pipeline"]
    modules = re.findall(r"module=(/home/pipeline-server/gvapython/\S+\.py)", gst)
    expected = "telemetry-overlay-pymavlink.py"
    assert f"/home/pipeline-server/gvapython/{expected}" in modules
    for module in modules:
        local = repo.VA / "gvapython" / module.rsplit("/", 1)[1]
        # mqtt_publisher/ ships inside the DLSPS image; everything else must be in this repository
        assert "/mqtt_publisher/" in module or local.is_file(), f"{module} not in uav-vision-analytics/gvapython"


def test_overlay_script_exists_and_matches_the_deployment():
    each(CASES, _overlay_script_exists_and_matches_the_deployment)


def _the_detection_log_file_is_a_parameter_not_a_baked_value(key, name):
    """GStreamer refuses to set `file-path` twice: a baked `file-path=/dev/null` would stay and a destination.metadata file
    request would write nothing. So the element has none and the path is the parameter detection_log_path (/dev/null by default
    in the camera parser); a hand-made request may use destination.metadata (type file) or the parameter instead."""
    p = _get(key, name)
    assert re.search(r"gvametapublish name=destination method=file(?: |$)", p["pipeline"])
    assert "file-path" not in p["pipeline"]
    spec = p["parameters"]["properties"]["detection_log_path"]
    assert _elements(spec) == [{"name": "destination", "property": "file-path"}]
    assert re.search(spec["pattern"], "/dev/null") and re.search(spec["pattern"], f"{RES}/results.jsonl")
    assert not re.search(spec["pattern"], "/tmp/x.jsonl") and not re.search(spec["pattern"], f"{RES}/../x.jsonl")


def test_the_detection_log_file_is_a_parameter_not_a_baked_value():
    each(CASES, _the_detection_log_file_is_a_parameter_not_a_baked_value)


def _captioning_pipelines_have_the_vlm_element_and_publish_to_mqtt_themselves(key, name):
    p = _get(key, name)
    gst = p["pipeline"]
    for needed in ("gvagenai name=captioner", "model-instance-id=", "model-path=", "prompt=", "generation-config=", "chunk-size=1",
                   "gvametapublish name=mqtt_publisher method=mqtt address=broker:1883"):
        assert needed in gst, f"missing {needed}"
    # the caption is published by the pipeline (a flat {"result", "metrics"} message, like DLSPS 1.0); a destination.metadata
    # of type mqtt would add a second sink that publishes every frame's detections
    assert "mqttsinkpy" not in gst and "MQTTPublisher" not in gst
    props = p["parameters"]["properties"]
    assert {"captioner_model_path", "captioner_instance_id", "captioner_prompt", "captioner_generation_config", "mqtt_topic"} <= set(props)
    assert _elements(props["mqtt_topic"]) == [{"name": "mqtt_publisher", "property": "topic"}]
    assert "topic=" not in gst, "a baked topic= would be a second topic= once the request sets it"
    assert props["captioner_model_path"]["pattern"].startswith(f"^{RES}/ov_models/")


def test_captioning_pipelines_have_the_vlm_element_and_publish_to_mqtt_themselves():
    each([c for c in CASES if NAME.match(c[1]).group(3)], _captioning_pipelines_have_the_vlm_element_and_publish_to_mqtt_themselves)


def _the_vlm_looks_at_one_frame_in_five_seconds_so_it_keeps_up(key, name):
    """The caption cadence: videorate drops the branch to 1 frame / 5 s in front of the VLM (gvagenai frame-rate=0 = every frame it gets)."""
    gst = _get(key, name)["pipeline"]
    assert re.search(r"videorate drop-only=true ! video/x-raw,framerate=1/5 ", gst)
    assert re.search(r"gvagenai [^!]*\bframe-rate=0\b", gst)
    assert re.search(r"generation-config=\"max_new_tokens=\d+", gst)


def test_the_vlm_looks_at_one_frame_in_five_seconds_so_it_keeps_up():
    each([c for c in CASES if NAME.match(c[1]).group(3)], _the_vlm_looks_at_one_frame_in_five_seconds_so_it_keeps_up)


def _the_caption_branch_sits_in_a_tee_with_a_leaky_queue_so_a_slow_vlm_cannot_block_the_stream(key, name):
    gst = _get(key, name)["pipeline"]
    if not NAME.match(name).group(3):
        assert "tee name=" not in gst
        return
    assert gst.count("tee name=split allow-not-linked=true") == 1
    assert re.search(r"split\. ! queue leaky=downstream max-size-buffers=2 ! videorate ", gst), "the VLM branch needs a leaky queue"
    assert re.search(r"split\. ! queue ! gvadetect ", gst)


def test_the_caption_branch_sits_in_a_tee_with_a_leaky_queue_so_a_slow_vlm_cannot_block_the_stream():
    each(CASES, _the_caption_branch_sits_in_a_tee_with_a_leaky_queue_so_a_slow_vlm_cannot_block_the_stream)


def _detection_model_must_live_below_the_models_folder(key, name):
    props = _get(key, name)["parameters"]["properties"]
    assert props["detection_model"]["pattern"].startswith(f"^{RES}/models/")
    assert props["detection_model"]["pattern"].endswith(r"\.xml$")
    assert re.match(props["detection_model"]["pattern"], props["detection_model"]["default"])


def test_detection_model_must_live_below_the_models_folder():
    each(CASES, _detection_model_must_live_below_the_models_folder)


def test_no_start_request_in_the_repository_sends_a_metadata_path_outside_resources():
    """P1 for the whole repository: JSON bodies in code, scripts and guides keep destination.metadata below resources."""
    pattern = re.compile(r'"metadata"\s*:\s*\{[^{}]*?"path"\s*:\s*"([^"]+)"', re.S)
    bad = []
    for component in repo.COMPONENTS.values():
        for path in repo.files(component, "*"):
            if path.suffix not in (".md", ".py", ".sh", ".json", ".yaml", ".yml"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for match in pattern.finditer(text):
                if not match.group(1).startswith(RES + "/"):
                    line = text[:match.start()].count("\n") + 1
                    bad.append(f"{path.relative_to(repo.ROOT)}:{line}: metadata path {match.group(1)}")
    assert not bad, "DLSPS rc3 rejects these:\n  " + "\n  ".join(bad)


# ── the camera parser and the schemas must accept and reject the same values (P5) ─────────────────────────────

def _schema(key, prop, pipeline=None):
    pipelines = _pipelines(key)
    spec = next(p for p in pipelines if prop in p["parameters"]["properties"] and (pipeline is None or p["name"] == pipeline))
    return spec["parameters"]["properties"][prop]


def _accepts(pattern, value):
    return re.match(pattern, value) is not None


VALID_LABELS = ["front-CPU", "a", "A_1-b", "x" * 48]
INVALID_LABELS = ["", "has space", "semi;colon", "x" * 49, "quo\"te", "a/b"]
VIDEOS = [("uav_sample_front.avi", True), ("a.mp4", True), ("b-c_d.mkv", True), ("clip.ts", True),
          ("a.mov", False), ("dir/a.avi", False), ("a b.avi", False), ("a.avi;rm", False), (".avi", False)]
TOPICS = [("uav/caption/front", True), ("uav/caption/a_b-1", True), ("uav/caption/", False), ("uav/other/x", False),
          ("uav/caption/a b", False), ("uav/caption/" + "x" * 49, False), ("uav/caption/a/b", False)]
PROMPTS = [("Describe what you see in the scene.", True), ("What's there? Yes, here - ok.", True),
           ("bad \"quote\"", False), ("semi;colon", False), ("$(rm)", False), ("new\nline", False), ("", False)]
DEVICES = [("/dev/video0", True), ("/dev/video12", True), ("/dev/v4l/by-id/usb-Intel_RealSense-video-index0", True),
           ("/dev/v4l/by-path/pci-0000:00:14.0-usb-0:1:1.0-video-index0", True), ("/dev/null", False),
           ("/dev/video", False), ("/dev/video1234", False), ("/dev/v4l/by-id/a b", False), ("/etc/passwd", False)]
REL_MODELS = [("yolo11s/yolo11s_openvino_model/yolo11s.xml", True), ("m.xml", True), ("a/b.bin", False),
              ("a b.xml", False), ("a;b.xml", False), ("a/b.xml.bak", False)]
VLM_FOLDERS = [("InternVL2-1B", True), ("gemma-4-E4B-it-int8-ov", True), ("a.b_c", True), ("a b", False),
               ("a;b", False), ("a$b", False)]


def _value_for(prop, value):
    """What the camera file parser sends for a value the user chose (scripts/camera_config.py build_plan)."""
    return {"video": f"{RES}/videos/{value}", "captioner_prompt": f'"{value}"'}.get(prop, value)


def _schema_pattern_and_parser_pattern_agree(prop, parser, samples):
    """The parser's rules and the schema's documentation of them say the same."""
    cc = va.camera_config()
    spec = _schema("pymavlink", prop) if prop != "device" else _schema("realsense", prop)
    pattern = spec["items"]["pattern"] if spec["type"] == "array" else spec["pattern"]
    for value, expected in samples:
        assert (getattr(cc, parser).match(value) is not None) == expected, f"parser {parser}: {value!r} should be {expected}"
        assert _accepts(pattern, _value_for(prop, value)) == expected, f"schema {prop}: {value!r} should be {expected}"


def test_schema_pattern_and_parser_pattern_agree():
    each([
    ("overlay_label", "_PATH", [(v, True) for v in VALID_LABELS] + [(v, False) for v in INVALID_LABELS]),
    ("video", "_VIDEO", VIDEOS),
    ("captioner_prompt", "_PROMPT", PROMPTS),
    ("device", "_DEVICE", DEVICES),
], _schema_pattern_and_parser_pattern_agree)


def test_the_caption_topic_rule_of_the_parser_is_the_one_of_the_schema():
    cc = va.camera_config()
    for value, expected in TOPICS:
        assert (cc._TOPIC.match(value) is not None) == expected, value
    # the schema may be wider (a hand-made request is free to choose any topic below uav/caption/)
    pattern = _schema("pymavlink", "mqtt_topic")["pattern"]
    assert all(_accepts(pattern, value) for value, expected in TOPICS if expected)


def _detection_model_rule_agrees_with_the_parser(key):
    cc = va.camera_config()
    pattern = _schema(key, "detection_model")["pattern"]
    for value, expected in REL_MODELS:
        assert _accepts(pattern, f"{RES}/models/{value}") == expected, value
        assert (cc._REL_MODEL.match(value) is not None) == expected, value


def test_detection_model_rule_agrees_with_the_parser():
    each(CONFIGS, _detection_model_rule_agrees_with_the_parser)


def _vlm_folder_rule_agrees_with_the_parser(key):
    cc = va.camera_config()
    pattern = _schema(key, "captioner_model_path")["pattern"]
    for value, expected in VLM_FOLDERS:
        for device in ("cpu", "gpu"):
            assert _accepts(pattern, f"{RES}/ov_models/{device}/{value}") == expected, value
        assert (cc._VLM_MODEL.match(value) is not None) == expected, value


def test_vlm_folder_rule_agrees_with_the_parser():
    each(CONFIGS, _vlm_folder_rule_agrees_with_the_parser)


def _bounds(model, field):
    info = model.model_fields[field]
    found = {}
    for meta in info.metadata:
        for key in ("ge", "le"):
            if hasattr(meta, key):
                found[key] = getattr(meta, key)
    return found


def test_caption_length_limits_agree_with_the_generation_config_pattern():
    cc = va.camera_config()
    bounds = _bounds(cc.Captioning, "max_new_tokens")
    pattern = _schema("pymavlink", "captioner_generation_config")["pattern"]
    tail = ",num_beams=1,do_sample=false,temperature=0.1,repetition_penalty=1.1"
    for tokens in (bounds["ge"], 50, bounds["le"]):
        assert _accepts(pattern, f"max_new_tokens={tokens}{tail}"), tokens
    for bad in ("max_new_tokens=-1" + tail, "max_new_tokens=x" + tail, "max_new_tokens=5;rm" + tail, "max_new_tokens=5"):
        assert not _accepts(pattern, bad), bad


# ── every pipeline the parser can ask for exists (P5) ─────────────────────────────────────────────────────────

DEVICES3 = ("cpu", "gpu", "npu")
VLMS = (None, "cpu", "gpu")


def _expected(prefix):
    return {f"{prefix}_{d}" + (f"_{v}" if v else "") for d, v in itertools.product(DEVICES3, VLMS)}


def _every_device_combination_has_a_pipeline(key, prefix):
    have = {p["name"] for p in _pipelines(key)}
    missing = _expected(prefix) - have
    extra = {n for n in have if n.startswith(prefix)} - _expected(prefix)
    assert not missing, f"{key}: the parser can ask for {sorted(missing)}"
    assert not extra, f"{key}: pipelines the parser never selects {sorted(extra)}"


def test_every_device_combination_has_a_pipeline():
    each([("pymavlink", "uav_object_detection"), ("realsense", "uav_camera")], _every_device_combination_has_a_pipeline)


def test_standalone_config_has_the_live_camera_pipelines_the_guides_name():
    have = {p["name"] for p in _pipelines("pymavlink") if p["name"].startswith("uav_camera")}
    assert have == {"uav_camera_npu", "uav_camera_npu_gpu"}


def test_realsense_config_is_a_superset_of_the_live_camera_pipelines_of_the_standalone_config():
    standalone = {p["name"]: p for p in _pipelines("pymavlink") if p["name"].startswith("uav_camera")}
    realsense = {p["name"]: p for p in _pipelines("realsense")}
    for name, p in standalone.items():
        assert realsense[name]["pipeline"] == p["pipeline"], f"{name} differs between the two files"
        assert realsense[name]["parameters"] == p["parameters"], f"{name} parameters differ"


PATH_PROPS = ("detection_model", "captioner_model_path")


def test_model_path_patterns_do_not_let_a_request_climb_out_of_the_models_folder():
    """The camera file refuses `..`; the pipeline schema must too, as REST callers do not go through the camera file."""
    accepted = []
    for key, name in CASES:
        props = _get(key, name)["parameters"]["properties"]
        for prop in PATH_PROPS:
            if prop in props:
                pattern = props[prop]["pattern"]
                base = re.sub(r"^\^|\[A-Za-z0-9_./-\]\+.*$", "", pattern).replace("\\", "")
                if re.search(pattern, f"{base}../../../etc/x.xml"):
                    accepted.append(f"{name}.{prop}")
    assert not accepted, f"these patterns accept '..' in a model path: {accepted}"
