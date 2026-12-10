# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-20..: the DLSPS 2.0 topology: a pushed RTSP stream needs an RTSP server (mediamtx), and the server needs a clean proxy env."""
import re

import pytest

from lib import repo

STACKS = [("pymavlink", repo.VA / "docker-compose-pymavlink.yml"), ("uavsdk", repo.VA / "docker-compose-uavsdk.yml")]
IDS = [s[0] for s in STACKS]


def services(path):
    return repo.compose_services(path)


def env_of(spec):
    out = {}
    for item in spec.get("environment") or []:
        key, _, value = item.partition("=")
        out[key] = value
    return out


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_the_pipeline_server_pushes_its_rtsp_streams_to_a_service_that_exists(name, path):
    svc = services(path)
    env = env_of(svc["dlstreamer-pipeline-server"])
    assert env["RTSP_HOST"] in svc, f"RTSP_HOST={env['RTSP_HOST']} is not a service of {path.name}"
    assert env["ENABLE_RTSP"] == "true"


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_mediamtx_listens_where_the_pipeline_server_pushes_and_nginx_reads(name, path):
    svc = services(path)
    mediamtx = svc["mediamtx"]
    port = env_of(svc["dlstreamer-pipeline-server"])["RTSP_PORT"]
    assert f":{port}" in env_of(mediamtx)["MTX_RTSPADDRESS"]
    nginx = (repo.VA / "configs/nginx" / f"nginx-{name}.conf").read_text(encoding="utf-8")
    assert re.search(rf"proxy_pass mediamtx:{port};", nginx)


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_mediamtx_image_is_pinned_and_publishes_nothing_to_the_host(name, path):
    mediamtx = services(path)["mediamtx"]
    assert re.fullmatch(r"[\w./-]+/mediamtx:\d+\.\d+\.\d+", mediamtx["image"]), mediamtx["image"]
    assert "ports" not in mediamtx, "only nginx publishes the RTSP port"


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_only_the_rtsp_listener_of_mediamtx_is_on(name, path):
    env = env_of(services(path)["mediamtx"])
    for off in ("MTX_API", "MTX_METRICS", "MTX_RTMP", "MTX_HLS", "MTX_WEBRTC", "MTX_SRT"):
        assert env.get(off) == "no", f"{off} should be switched off"


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_the_pipeline_server_starts_after_mediamtx(name, path):
    assert "mediamtx" in services(path)["dlstreamer-pipeline-server"]["depends_on"]


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_mediamtx_is_on_the_no_proxy_list_of_the_pipeline_server(name, path):
    """GLib sends all TCP, not only HTTP, through http_proxy: without this the RTSP push goes to the corporate proxy."""
    env = env_of(services(path)["dlstreamer-pipeline-server"])
    for key in ("no_proxy", "NO_PROXY"):
        assert re.search(r"(^|,)mediamtx(,|$)", env[key]), f"{key} = {env[key]}"


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_the_pipeline_server_runs_without_proxy_variables_and_needs_no_extra_file(name, path):
    """Docker copies the host's proxy settings into every container. The MQTT client of gvametapublish (Paho) then sends every
    connection through the proxy whatever no_proxy says (measured: 0 of 8 messages arrive), so the image's own entrypoint is
    started under `env -u`: one line in the compose file, no script, no patched file of the image."""
    spec = services(path)["dlstreamer-pipeline-server"]
    assert spec["entrypoint"] == ["env", "-u", "http_proxy", "-u", "https_proxy", "-u", "HTTP_PROXY", "-u", "HTTPS_PROXY", "./run.sh"]
    assert not (repo.VA / "scripts/dlsps_entrypoint.sh").exists()
    assert not (repo.VA / "scripts/compat_rtsp_bitrate_patch.py").exists()
    assert not any("compat" in v or "entrypoint" in v for v in spec["volumes"]), "no file of the image is replaced"


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_the_no_proxy_value_is_a_clean_list_without_empty_entries(name, path):
    """GLib (rtspclientsink) crashes with SIGSEGV on an empty entry, which the host's `no_proxy` ending with a comma
    produces when it is copied (validator exit code -11), so the list is fixed, not derived from the host's value."""
    env = env_of(services(path)["dlstreamer-pipeline-server"])
    assert env["no_proxy"] == env["NO_PROXY"]
    entries = env["no_proxy"].split(",")
    assert all(entries) and "${no_proxy" not in env["no_proxy"]
    assert {"mediamtx", "broker", "localhost", "127.0.0.1", "host.docker.internal"} <= set(entries)


@pytest.mark.parametrize("name,path", STACKS, ids=IDS)
def test_the_pipeline_manager_script_is_mounted_into_the_container(name, path):
    volumes = services(path)["dlstreamer-pipeline-server"]["volumes"]
    assert any(v.startswith("./scripts/mavlink_pipeline_manager.py:/home/pipeline-server/scripts/pipeline_manager.py") for v in volumes)
    assert any(v.startswith("./scripts/camera_config.py:/home/pipeline-server/scripts/camera_config.py") for v in volumes)


def test_both_nginx_files_forward_rtsp_to_mediamtx_and_never_to_the_pipeline_server():
    for name, _ in STACKS:
        text = (repo.VA / "configs/nginx" / f"nginx-{name}.conf").read_text(encoding="utf-8")
        assert "proxy_pass mediamtx:8555;" in text and "proxy_pass dlstreamer-pipeline-server:8555" not in text


def test_the_pymavlink_stack_builds_its_mavlink_router_from_this_folder_and_needs_no_sdk_folder():
    """`make pymav-up` builds the router from configs/mavlink-router; nothing points outside uav-vision-analytics."""
    compose = (repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")
    router = services(repo.VA / "docker-compose-pymavlink.yml")["mavlink-router"]
    context = repo.VA / router["build"]["context"]
    assert context.resolve() == (repo.VA / "configs/mavlink-router").resolve() and (context / "Dockerfile").is_file()
    assert (context / "main.conf").is_file() and any("main.conf" in v for v in router["volumes"])
    assert "uav-mission-compute-sdk" not in compose and "../" not in compose
    assert router["image"] == "uav-vision-analytics-mavlink-router:local"
    makefile = (repo.VA / "Makefile").read_text(encoding="utf-8")
    assert "uav-vision-analytics-mavlink-router:local" in makefile, "pymav-up must build it when the image is missing"
