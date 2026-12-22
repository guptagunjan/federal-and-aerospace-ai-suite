# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-03, GS-04: what the dashboard learns about each camera from the UAV host's pipelines."""
import pytest

from lib import fakes, va

HOST = {"host": "10.0.0.5"}
PIPELINES = sorted({p["name"] for key in va.CONFIG_FILES.values() for p in va.pipeline_config(key)})


def front(**kw):
    return fakes.instance("uav_object_detection_npu_gpu", "uav-front-camera", parameters={
        "detection_model": "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
        "captioner_model_path": "/home/pipeline-server/resources/ov_models/gpu/InternVL2-1B",
        "captioner_prompt": "Describe.", "captioner_max_new_tokens": 50, "mqtt_topic": "uav/caption/front_camera",
        "video": "uav_sample_front.avi", "overlay_label": "front-camera-NPU-GPU-Caption"}, **kw)


def cameras(client, **params):
    return client.get("/api/detect-pipelines", params={**HOST, **params}).json()


# ── detect-pipelines ──────────────────────────────────────────────────────────

def test_a_running_pipeline_with_an_rtsp_destination_is_a_camera(client, uav):
    uav.instances.append(front())
    data = cameras(client)
    assert data["reachable"] is True and len(data["cameras"]) == 1
    cam = data["cameras"][0]
    assert cam["camera"] == "uav-front-camera" and cam["title"] == "front camera"
    assert cam["pipeline_name"] == "uav_object_detection_npu_gpu"
    assert (cam["detection_device"], cam["vlm_device"], cam["captioning"]) == ("npu", "gpu", True)
    assert cam["detection_model"] == "yolo11s.xml" and cam["vlm_model"] == "InternVL2-1B"
    assert cam["mqtt_topic"] == "uav/caption/front_camera" and cam["prompt"] == "Describe." and cam["max_new_tokens"] == 50
    assert cam["overlay"] is True and cam["video"] == "uav_sample_front.avi" and cam["label"] == "front-camera-NPU-GPU-Caption"


def front_v2(**kw):
    """The request the DLSPS 2.0 pipeline manager sends for a captioning camera (as captured from a running stack)."""
    return fakes.instance("uav_object_detection_npu_gpu", "uav-front-camera", v2=True,
                          parameters={
        "mqtt_topic": "uav/caption/front_camera",
        "video": "/home/pipeline-server/resources/videos/uav_sample_front.avi",
        "detection_model": "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
        "captioner_model_path": "/home/pipeline-server/resources/ov_models/gpu/InternVL2-1B",
        "captioner_prompt": "Describe what you see.",
        "captioner_generation_config": "max_new_tokens=70,num_beams=1,do_sample=false,temperature=0.1,repetition_penalty=1.1",
        "overlay_label": ["front-camera-NPU-GPU-Caption"]}, **kw)


def test_a_dlsps_2_captioning_camera_is_recognised_with_all_its_details(client, uav):
    uav.instances.append(front_v2())
    cam = cameras(client)["cameras"][0]
    assert cam["camera"] == "uav-front-camera", "the stream path ends the rtsp_location parameter"
    assert cam["pipeline_name"] == "uav_object_detection_npu_gpu"
    assert (cam["detection_device"], cam["vlm_device"], cam["captioning"]) == ("npu", "gpu", True)
    assert cam["mqtt_topic"] == "uav/caption/front_camera"
    assert cam["prompt"] == "Describe what you see." and cam["max_new_tokens"] == 70
    assert cam["label"] == "front-camera-NPU-GPU-Caption" and cam["video"] == "uav_sample_front.avi"
    assert cam["detection_model"] == "yolo11s.xml" and cam["vlm_model"] == "InternVL2-1B"


def test_a_dlsps_2_topic_chosen_in_the_camera_file_is_used(client, uav):
    instance = front_v2()
    instance["request"]["parameters"]["mqtt_topic"] = "uav/caption/custom"
    uav.instances.append(instance)
    assert cameras(client)["cameras"][0]["mqtt_topic"] == "uav/caption/custom"


def test_a_dlsps_2_camera_without_captions_has_no_topic(client, uav):
    uav.instances.append(fakes.instance("uav_object_detection_cpu", "uav-back-camera", v2=True, parameters={"overlay_label": ["back-camera-CPU"]}))
    cam = cameras(client)["cameras"][0]
    assert cam["captioning"] is False and cam["mqtt_topic"] is None and cam["vlm_device"] is None


def test_a_dlsps_2_live_camera_shows_its_size(client, uav):
    uav.instances.append(fakes.instance("uav_camera_npu", "uav-cam", v2=True, parameters={
        "device": "/dev/video0", "camera_caps": "video/x-raw,width=640,height=480,framerate=15/1", "overlay_label": ["cam-NPU"]}))
    cam = cameras(client)["cameras"][0]
    assert cam["device"] == "/dev/video0" and cam["camera_size"] == "640x480"


def test_a_dlsps_1_request_is_still_understood(client, uav):
    uav.instances.append(front())
    assert cameras(client)["cameras"][0]["max_new_tokens"] == 50


def test_nothing_running_means_no_cameras(client, uav):
    assert cameras(client) == {"reachable": True, "cameras": []}


def test_only_running_instances_are_cameras(client, uav):
    uav.instances += [front(state="ABORTED"), fakes.instance("uav_object_detection_cpu", "uav-back-camera", state="QUEUED"),
                      fakes.instance("uav_object_detection_cpu", "uav-bottom-camera", state="RUNNING")]
    assert [c["camera"] for c in cameras(client)["cameras"]] == ["uav-bottom-camera"]


def test_an_unreachable_host_is_reported_not_raised(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "_remote_base", lambda host: "http://127.0.0.1:9")
    assert cameras(client) == {"reachable": False, "cameras": []}


@pytest.mark.parametrize("name", PIPELINES)
def test_every_pipeline_name_gives_the_right_devices_and_captioning(client, uav, name):
    uav.instances.append(fakes.instance(name, "uav-cam", parameters={"mqtt_topic": "uav/caption/cam"}))
    cam = cameras(client)["cameras"][0]
    parts = name.split("_")
    rest = parts[3:] if name.startswith("uav_object_detection") else parts[2:]
    expected_det = rest[0]
    expected_vlm = rest[1] if len(rest) > 1 else None
    assert cam["detection_device"] == expected_det
    assert cam["vlm_device"] == expected_vlm and cam["captioning"] is bool(expected_vlm)
    assert (cam["mqtt_topic"] is not None) is bool(expected_vlm)


def test_the_old_caption_pipeline_name_is_still_understood(client, uav):
    """A UAV host that has not been updated keeps working."""
    uav.instances.append(fakes.instance("uav_object_detection_npu_caption", "uav-old-camera"))
    cam = cameras(client)["cameras"][0]
    assert cam["detection_device"] == "npu" and cam["captioning"] is True and cam["vlm_device"] is None
    assert cam["mqtt_topic"] == "uav/caption/old_camera"


def test_the_caption_topic_defaults_to_the_stream_name(client, uav):
    uav.instances.append(fakes.instance("uav_object_detection_cpu_cpu", "uav-front-camera"))
    assert cameras(client)["cameras"][0]["mqtt_topic"] == "uav/caption/front_camera"


def test_overlay_false_is_reported(client, uav):
    uav.instances.append(fakes.instance("uav_object_detection_cpu", "uav-a", frame_extra={"overlay": False}))
    assert cameras(client)["cameras"][0]["overlay"] is False


def test_overlay_false_is_reported_from_the_dlsps_2_display_config(client, uav):
    uav.instances.append(fakes.instance("uav_object_detection_cpu", "uav-a", v2=True, parameters={"overlay_displ_cfg": "thickness=6,show-roi=none"}))
    uav.instances.append(fakes.instance("uav_object_detection_cpu", "uav-b", v2=True, parameters={"overlay_label": ["b"], "overlay_displ_cfg": "thickness=6"}))
    assert {c["camera"]: c["overlay"] for c in cameras(client)["cameras"]} == {"uav-a": False, "uav-b": True}


def test_a_frame_destination_given_as_a_list_is_understood(client, uav):
    uav.instances.append(fakes.instance("uav_object_detection_cpu", "uav-a", frame_as_list=True))
    assert [c["camera"] for c in cameras(client)["cameras"]] == ["uav-a"]


def test_a_live_camera_is_described_by_its_device_and_size(client, uav):
    uav.instances.append(fakes.instance("uav_camera_npu", "uav-cam", parameters={"device": "/dev/video4", "camera_width": 1280, "camera_height": 720}))
    cam = cameras(client)["cameras"][0]
    assert cam["device"] == "/dev/video4" and cam["camera_size"] == "1280x720" and cam["video"] is None


def test_the_newest_running_instance_wins_for_a_stream_path(client, uav):
    """A stale run on the same path must never hide the live one."""
    uav.instances += [fakes.instance("uav_object_detection_cpu", "uav-a", start_time=1.0, instance_id="old"),
                      fakes.instance("uav_object_detection_gpu", "uav-a", start_time=9.0, instance_id="new")]
    cams = cameras(client)["cameras"]
    assert len(cams) == 1 and cams[0]["pipeline_name"] == "uav_object_detection_gpu"


def test_stream_paths_that_are_not_valid_camera_names_are_ignored(client, uav):
    uav.instances += [fakes.instance("uav_object_detection_cpu", "bad path"), fakes.instance("uav_object_detection_cpu", "uav-ok")]
    assert [c["camera"] for c in cameras(client)["cameras"]] == ["uav-ok"]


def test_cameras_are_ordered_front_bottom_back_then_alphabetically(client, uav):
    for path in ("uav-zeta-camera", "uav-back-camera", "uav-alpha-camera", "uav-front-camera", "uav-bottom-camera"):
        uav.instances.append(fakes.instance("uav_object_detection_cpu", path))
    assert [c["camera"] for c in cameras(client)["cameras"]] == [
        "uav-front-camera", "uav-bottom-camera", "uav-back-camera", "uav-alpha-camera", "uav-zeta-camera"]


def test_the_camera_order_is_configurable(client, uav, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "CAMERA_ORDER", ["rear", "forward"])
    for path in ("uav-forward-camera", "uav-rear-camera", "uav-nadir-camera"):
        uav.instances.append(fakes.instance("uav_object_detection_cpu", path))
    assert [c["camera"] for c in cameras(client)["cameras"]] == ["uav-rear-camera", "uav-forward-camera", "uav-nadir-camera"]


def test_the_group_name_is_not_taken_for_the_pipeline(client, uav):
    """DLSPS reports request.pipeline.name = user_defined_pipelines for everything; version holds the real name."""
    uav.instances.append(fakes.instance("uav_object_detection_gpu", "uav-a"))
    assert cameras(client)["cameras"][0]["pipeline_name"] == "uav_object_detection_gpu"


# ── pipeline-info (one camera) ────────────────────────────────────────────────

def info(client, camera="uav-front-camera"):
    return client.get("/api/pipeline-info", params={**HOST, "camera": camera}).json()


def test_pipeline_info_of_a_captioning_camera(client, uav):
    uav.instances.append(front())
    data = info(client)
    assert data["reachable"] and data["rtsp_available"] and data["captioning"] and data["caption_topic"] == "uav/caption/front_camera"
    assert data["state"] == "RUNNING" and data["pipeline_name"] == "uav_object_detection_npu_gpu" and data["rtsp_path"] == "uav-front-camera"


def test_pipeline_info_keeps_the_caption_history_warm_for_captioning_cameras_only(client, uav):
    uav.instances += [front(), fakes.instance("uav_object_detection_cpu", "uav-back-camera")]
    info(client)
    info(client, "uav-back-camera")
    assert client.noted == [("10.0.0.5", "uav-front-camera", "uav/caption/front_camera")]


def test_pipeline_info_of_a_camera_that_is_not_streaming(client, uav):
    uav.instances.append(front())
    data = info(client, "uav-other")
    assert data["reachable"] is True and data["rtsp_available"] is False and data["pipeline_name"] is None
    assert data["title"] == "other"


def test_pipeline_info_also_reports_a_stopped_stream(client, uav):
    uav.instances.append(front(state="ABORTED"))
    data = info(client)
    assert data["rtsp_available"] is True and data["state"] == "ABORTED"


def test_pipeline_info_of_an_unreachable_host(client, gs_main, monkeypatch):
    monkeypatch.setattr(gs_main, "_remote_base", lambda host: "http://127.0.0.1:9")
    data = info(client)
    assert data["reachable"] is False and data["rtsp_available"] is False and data["captioning"] is False


def test_the_backend_only_reads_from_the_uav_host(client, uav):
    """It never starts or stops pipelines on the remote stack."""
    uav.instances.append(front())
    cameras(client)
    info(client)
    assert {method for method, *_ in uav.requests} == {"GET"}
