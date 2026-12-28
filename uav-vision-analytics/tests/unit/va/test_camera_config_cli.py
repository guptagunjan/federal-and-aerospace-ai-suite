# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-03: `camera_config.py check|plan|schema`, which `make check-cameras` runs inside the container."""

import json
import subprocess
import sys

import pytest

from lib import repo, va

SCRIPT = str(repo.VA / "scripts" / "camera_config.py")


@pytest.fixture
def env(tmp_path):
    """Resources folder with the default files, and the pipeline server's config.json of the standalone stack."""
    for rel in (
        "videos/uav_sample_front.avi",
        "videos/uav_sample_bottom.avi",
        "videos/uav_sample_back.avi",
        "models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
        "ov_models/gpu/InternVL2-1B/m.xml",
        "ov_models/cpu/InternVL2-1B/m.xml",
    ):
        f = tmp_path / "resources" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    return {
        "PIPELINE_RESOURCES_DIR": str(tmp_path / "resources"),
        "PIPELINES_CONFIG": str(repo.VA / "configs/config-pymavlink.json"),
        "CAMERAS_CONFIG": str(repo.VA / "configs/cameras-pymavlink.yaml"),
        "PATH": "/usr/bin:/bin",
    }


def run(args, env):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60)


def write(tmp_path, text):
    f = tmp_path / "cameras.yaml"
    f.write_text(text)
    return str(f)


def test_check_the_shipped_file(env):
    result = run(["check"], env)
    assert result.returncode == 0, result.stderr
    first = result.stdout.splitlines()[0]
    assert "valid, 3 camera(s) enabled" in first
    assert "camera" in result.stdout and "pipeline" in result.stdout and "uav-front-camera" in result.stdout


def test_check_prints_a_table_with_one_row_per_enabled_camera(env, tmp_path):
    f = write(tmp_path, "cameras:\n  - id: a\n  - id: b\n    enabled: false\n")
    out = run(["check", f], env).stdout
    assert "valid, 1 camera(s) enabled, disabled: b" in out
    assert "uav_object_detection_npu" in out


def test_check_reports_every_problem_and_exits_1(env, tmp_path):
    f = write(tmp_path, "cameras:\n  - id: A\n    video: x.mov\n    detection: {device: tpu}\n")
    result = run(["check", f], env)
    assert result.returncode == 1
    assert "NOT valid" in result.stderr
    assert result.stderr.count("cameras.0.") >= 3


def test_check_names_the_missing_model_file(env, tmp_path):
    f = write(tmp_path, "cameras:\n  - id: a\n    detection: {model: nowhere/x.xml}\n")
    result = run(["check", f], env)
    assert result.returncode == 1 and "detection model not found" in result.stderr and "nowhere/x.xml" in result.stderr


def test_check_without_a_file_uses_CAMERAS_CONFIG(env):
    assert "cameras-pymavlink.yaml: valid" in run(["check"], env).stdout


def test_check_a_missing_file(env, tmp_path):
    result = run(["check", str(tmp_path / "missing.yaml")], env)
    assert result.returncode == 1 and "cannot read" in result.stderr


def test_check_a_pipeline_the_server_lacks(env, tmp_path):
    f = write(tmp_path, "cameras:\n  - id: a\n    detection: {device: cpu}\n    device: /dev/video0\n")
    result = run(["check", f], env)
    assert result.returncode == 1 and "uav_camera_cpu" in result.stderr


def test_plan_is_json_with_the_start_requests(env):
    result = run(["plan"], env)
    assert result.returncode == 0, result.stderr
    plans = json.loads(result.stdout)
    assert len(plans) == 3
    for item in plans:
        assert {"camera_id", "pipeline", "rtsp_path", "mqtt_topic", "request"} <= set(item)
        assert set(item["request"]) == {"destination", "parameters"}


def test_schema_is_json(env):
    result = run(["schema"], env)
    assert result.returncode == 0
    assert "Camera" in json.loads(result.stdout)["$defs"]


def test_an_unknown_command_prints_the_usage_and_exits_2(env):
    result = run(["frobnicate"], env)
    assert result.returncode == 2 and "check [FILE]" in result.stdout


def test_default_command_is_check(env):
    assert run([], env).returncode == 0


def test_the_module_does_not_need_mavlink_or_the_manager():
    """The REST API or a web UI can reuse it (module docstring)."""
    text = (repo.VA / "scripts/camera_config.py").read_text(encoding="utf-8")
    for forbidden in ("import pymavlink", "from pymavlink", "import requests", "import mavlink_pipeline_manager"):
        assert forbidden not in text, forbidden


cc = va.camera_config()
GOOD = "version: 1\ncameras:\n  - id: a\n  - id: b\n    enabled: false\n"


@pytest.fixture
def file(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    original = cc.build_plan
    monkeypatch.setattr(cc, "build_plan", lambda *a, **k: original(*a, **{**k, "check_files": False}))
    path = tmp_path / "cameras.yaml"
    path.write_text(GOOD)
    return str(path)


def test_check_lists_enabled_and_disabled_cameras(file, capsys):
    assert cc.main(["check", file]) == 0
    out = capsys.readouterr().out
    assert "1 camera(s) enabled, disabled: b" in out and "uav_object_detection_" in out


def test_no_command_means_check(file, capsys, monkeypatch):
    monkeypatch.setattr(cc, "DEFAULT_FILE", file)
    assert cc.main([]) == 0 and "valid" in capsys.readouterr().out


def test_plan_prints_the_requests_as_json(file, capsys):
    assert cc.main(["plan", file]) == 0
    plans = json.loads(capsys.readouterr().out)
    assert [p["camera_id"] for p in plans] == ["a"] and plans[0]["request"]["parameters"]["video"]


def test_schema_prints_a_json_schema(capsys):
    assert cc.main(["schema"]) == 0
    assert "cameras" in json.loads(capsys.readouterr().out)["properties"]


def test_an_unknown_command_prints_the_help_and_fails(capsys):
    assert cc.main(["frobnicate"]) == 2
    assert capsys.readouterr().out


@pytest.mark.parametrize("text", ["cameras: [", "version: 1\ncameras:\n  - id: Bad Id\n", "version: 2\ncameras: []\n", ""])
def test_a_bad_file_says_not_valid_and_fails(tmp_path, monkeypatch, capsys, text):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    path = tmp_path / "bad.yaml"
    path.write_text(text)
    assert cc.main(["check", str(path)]) == 1
    assert "NOT valid" in capsys.readouterr().err


def test_a_missing_file_says_not_valid_and_fails(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    assert cc.main(["check", str(tmp_path / "nope.yaml")]) == 1
    assert "NOT valid" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["", "a b", "x" * 40, "a/b"])
def test_a_bad_uav_id_is_refused(monkeypatch, value):
    monkeypatch.setenv("UAV_ID", value)
    with pytest.raises(cc.ConfigError):
        cc.uav_id()


def test_a_device_that_is_not_a_camera_is_reported(tmp_path):
    assert "not found" in cc._device_problem(str(tmp_path / "nope"))
    assert "not a camera device" in cc._device_problem(str(tmp_path))


def test_a_file_with_every_camera_disabled_is_valid_and_says_none_are_enabled(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cc, "load_pipeline_names", lambda: None)
    path = tmp_path / "off.yaml"
    path.write_text("version: 1\ncameras:\n  - id: a\n    enabled: false\n  - id: b\n    enabled: false\n")
    assert cc.main(["check", str(path)]) == 0
    assert "0 camera(s) enabled, disabled: a, b" in capsys.readouterr().out
