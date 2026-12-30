# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The cameras files that ship with the application are valid for the pipelines that ship with it."""

from functools import lru_cache

import pytest

from lib import repo, va

cc = va.camera_config()
FILES = [("cameras-pymavlink.yaml", "config-pymavlink"), ("cameras-uavsdk.yaml", "config-uavsdk")]
STANDALONE = "cameras-pymavlink.yaml"


@pytest.fixture(autouse=True)
def _uav_id(monkeypatch):
    monkeypatch.setenv("UAV_ID", "uav-1")


@lru_cache(maxsize=None)
def _load(name):
    return cc.load_config(str(repo.VA / "configs" / name))


def _pipelines(*configs):
    return {p["name"] for config in configs for p in va.pipeline_config(config)}


@pytest.mark.parametrize("cameras,config", FILES)
def test_shipped_file_is_valid_against_its_pipelines(cameras, config):
    plans = cc.build_plan(_load(cameras), check_files=False, pipelines=_pipelines(config))
    assert len(plans) == 3
    assert len({p.rtsp_path for p in plans}) == len(plans), "two cameras on one stream path"
    topics = [p.mqtt_topic for p in plans if p.mqtt_topic]
    assert len(topics) == len(set(topics)), "two cameras publish captions on one topic"


@pytest.mark.parametrize("cameras,config", FILES)
def test_shipped_file_has_version_and_comments_for_every_option(cameras, config):
    text = (repo.VA / "configs" / cameras).read_text(encoding="utf-8")
    assert "version: 1" in text and "cpu | gpu | npu" in text, "the file must say which devices detection can use"
    for option in ("enabled:", "overlay:", "detection:", "captioning:", "device:", "model:", "prompt:", "max_new_tokens:"):
        assert option in text, f"{cameras} does not show {option}"


def test_standalone_cameras_read_the_sample_videos_that_ship():
    for camera in (c for c in _load(STANDALONE).cameras if c.enabled):
        assert camera.device is None and camera.rtsp is None
        assert (repo.VA / "resources/videos" / camera.video).is_file(), f"{camera.id}: {camera.video}"


def test_standalone_default_has_a_live_camera_example_that_is_disabled():
    """A live camera needs hardware, so the shipped example must not start without one."""
    live = [c for c in _load(STANDALONE).cameras if c.device]
    assert live and all(not c.enabled for c in live)


@pytest.mark.parametrize("configs", [("config-pymavlink",), ("config-pymavlink", "config-pymavlink-realsense")], ids=["standalone", "with-realsense"])
@pytest.mark.parametrize("captions,pipeline", [(False, "uav_camera_npu"), (True, "uav_camera_npu_gpu")], ids=["detection", "captions"])
def test_the_live_camera_example_runs_once_enabled(configs, captions, pipeline):
    """The example's comments say config-pymavlink.json already has its two pipelines; enabling it must not need a copy."""
    config = _load(STANDALONE).model_copy(deep=True)
    for camera in config.cameras:
        camera.enabled = camera.device is not None
        camera.captioning.enabled = captions
    plans = cc.build_plan(config, check_files=False, pipelines=_pipelines(*configs))
    assert [p.pipeline for p in plans] == [pipeline]
