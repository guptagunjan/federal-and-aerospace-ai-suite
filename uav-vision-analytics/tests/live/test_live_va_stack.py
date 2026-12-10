# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""LV-01..: the deployed Vision Analytics stack: containers, nginx, exposed ports, registered pipelines, MQTT."""
import re
import ssl
import socket
import uuid

import pytest
import requests

from lib import stack, va

pytestmark = pytest.mark.needs_docker
CONTAINERS = [f"uav-va-{n}" for n in ("broker", "px4", "mavlink-router", "dlstreamer-pipeline-server", "metrics-manager", "nginx")]


@pytest.mark.parametrize("name", CONTAINERS)
def test_container_is_running(name):
    running, health = stack.container_state(name)
    assert running, f"{name} is not running (make pymav-up)"
    assert health in (None, "healthy"), f"{name} is {health}"


def test_no_container_restarted_in_a_loop():
    for name in CONTAINERS:
        result = stack.docker("inspect", "-f", "{{.RestartCount}}", name)
        if result.returncode == 0:
            assert int(result.stdout.strip() or 0) < 5, f"{name} restarted {result.stdout.strip()} times"


def test_http_is_redirected_to_https(host_ip):
    reply = requests.get(f"http://{host_ip}/pipelines/status", allow_redirects=False, timeout=10, proxies={"http": None, "https": None})
    assert reply.status_code == 301
    assert reply.headers["Location"] == f"https://{host_ip}/pipelines/status"


def test_https_answers_with_the_security_headers(dlsps):
    headers = dlsps.get("/pipelines/status").headers
    assert headers["Strict-Transport-Security"].startswith("max-age=")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "SAMEORIGIN"


def test_tls_1_2_is_served_and_tls_1_0_is_not(host_ip):
    def handshake(version):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        context.minimum_version = context.maximum_version = version
        with socket.create_connection((host_ip, 443), timeout=8) as raw, context.wrap_socket(raw) as tls:
            return tls.version()
    assert handshake(ssl.TLSVersion.TLSv1_2) == "TLSv1.2"
    with pytest.raises((ssl.SSLError, OSError)):
        handshake(ssl.TLSVersion.TLSv1)


@pytest.mark.parametrize("port,what", [(80, "HTTP redirect"), (443, "REST"), (8555, "RTSP"), (1883, "MQTT")])
def test_the_ports_nginx_publishes_are_open(host_ip, port, what):
    assert stack.tcp_open(host_ip, port), f"{what} port {port} is closed on {host_ip}"


@pytest.mark.parametrize("name", ["uav-va-dlstreamer-pipeline-server", "uav-va-broker", "uav-va-px4", "uav-va-metrics-manager"])
def test_the_container_publishes_no_port_to_the_host(name):
    published = stack.docker("port", name).stdout.strip()
    assert published == "", f"{name} publishes {published}"


def test_only_the_expected_ports_are_published_by_the_stack():
    published = {}
    for name in CONTAINERS:
        out = stack.docker("port", name).stdout
        published[name] = sorted(set(re.findall(r"^(\d+/(?:tcp|udp))", out, re.M)))
    assert published["uav-va-nginx"] == ["1883/tcp", "443/tcp", "80/tcp", "8555/tcp"]
    assert published["uav-va-mavlink-router"] == ["14551/udp"]
    assert all(not v for k, v in published.items() if k not in ("uav-va-nginx", "uav-va-mavlink-router"))


def test_rest_is_published_on_the_configured_host_address_only(host_ip):
    out = stack.docker("port", "uav-va-nginx", "443").stdout.strip()
    assert out.startswith(f"{host_ip}:") or "0.0.0.0" not in out, out


def test_registered_pipelines_are_the_ones_of_the_config_file(dlsps):
    expected = {p["name"] for p in va.pipeline_config("config-pymavlink")}
    registered = dlsps.pipeline_names()
    assert registered == expected, {"missing": sorted(expected - registered), "unexpected": sorted(registered - expected)}


def test_registered_pipeline_parameters_are_the_ones_of_the_config_file(dlsps):
    """The server serves the schema of the file it was started with: same names, defaults, patterns and target elements."""
    def targets(element):
        items = element if isinstance(element, list) else [element or {}]
        return tuple((e.get("name"), e.get("property")) for e in items)

    def view(props):
        return {k: (v.get("default"), v.get("pattern"), targets(v.get("element"))) for k, v in props.items()}
    expected = {p["name"]: view(p["parameters"]["properties"]) for p in va.pipeline_config("config-pymavlink")}
    got = {(p.get("version") or p["name"]): view(p.get("parameters", {}).get("properties") or {}) for p in dlsps.pipelines()}
    differing = sorted(n for n in expected if got.get(n) != expected[n])
    assert not differing, f"{differing}: restart the pipeline server so it reads the current config file"


def test_the_pipeline_listing_is_json_and_nginx_does_not_cache_it(dlsps):
    reply = dlsps.get("/pipelines")
    assert reply.headers["Content-Type"].startswith("application/json")
    assert "max-age" not in reply.headers.get("Cache-Control", "")


def test_an_unknown_url_is_not_a_5xx(dlsps):
    assert dlsps.get("/no-such-page").status_code in (404, 405)


def test_the_models_and_videos_the_config_needs_are_in_the_container(dlsps):
    result = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", "ls /home/pipeline-server/resources/videos /home/pipeline-server/resources/models")
    assert result.returncode == 0, result.stderr
    assert "uav_sample_front.avi" in result.stdout and "yolo11s" in result.stdout


def test_the_cameras_file_is_mounted_as_a_folder_so_edits_are_seen(dlsps):
    result = stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", "ls /home/pipeline-server/configs/cameras-pymavlink.yaml")
    assert result.returncode == 0, result.stderr


# ── MQTT through nginx ────────────────────────────────────────────────────────

def test_mqtt_round_trip_through_nginx(host_ip):
    import paho.mqtt.client as mqtt

    topic = f"uav/test/{uuid.uuid4().hex[:8]}"
    got = {}

    def on_connect(client, userdata, flags, rc, props=None):
        client.subscribe(topic)

    def on_subscribe(client, userdata, mid, rcs, props=None):
        client.publish(topic, "ping")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect, client.on_subscribe = on_connect, on_subscribe
    client.on_message = lambda c, u, m: got.setdefault("payload", m.payload)
    client.connect(host_ip, 1883, 30)
    client.loop_start()
    try:
        assert stack.wait_for(lambda: got.get("payload"), 15, 0.2) == b"ping"
    finally:
        client.loop_stop()
        client.disconnect()


def test_an_unknown_rtsp_path_is_not_served(host_ip):
    if not stack.have("ffprobe"):
        pytest.skip("ffprobe is not installed")
    assert stack.rtsp_probe(f"rtsp://{host_ip}:8555/uav-test-does-not-exist", timeout=6) is None


# ── the proxy crash of DLSPS 2.0 (validator exited with code -11) ─────────────

def _server_environment():
    return stack.docker_exec(stack.DLSPS_CONTAINER, "sh", "-c", "tr '\\0' '\\n' < /proc/1/environ").stdout.splitlines()


def test_the_server_process_has_no_empty_no_proxy_entry():
    """GLib's proxy resolver crashes rtspclientsink on `a,,b` or a trailing comma; the compose file sets a clean list."""
    env = _server_environment()
    for name in ("no_proxy", "NO_PROXY"):
        values = [line.split("=", 1)[1] for line in env if line.startswith(name + "=")]
        assert values, f"{name} is not set"
        assert all(v and ",," not in v and not v.startswith(",") and not v.endswith(",") for v in values), values
        assert "mediamtx" in values[0].split(",") and "broker" in values[0].split(",")


def test_the_server_process_has_no_proxy_variable():
    """The MQTT client of gvametapublish (Paho) sends everything through a proxy whatever no_proxy says, so the entrypoint runs
    the server under `env -u`."""
    assert not [line for line in _server_environment() if line.lower().startswith(("http_proxy=", "https_proxy="))]


RTSP_PUSH = ("videotestsrc num-buffers=30 ! videoconvert ! openh264enc ! h264parse ! "
             "rtspclientsink name=s location=rtsp://mediamtx:8555/uav-test-noproxy")


def test_an_rtsp_push_works_in_the_environment_the_server_runs_in():
    """What the validator runs for every pipeline, with the proxy variables unset as for the server process (exit code -11 = SIGSEGV)."""
    out = stack.docker_exec(stack.DLSPS_CONTAINER, "env", "-u", "http_proxy", "-u", "https_proxy", "-u", "HTTP_PROXY", "-u", "HTTPS_PROXY", "bash", "-c",
                            f"cd /home/pipeline-server/src && timeout 90 python3 core/gst_validator.py --log-level ERROR \"{RTSP_PUSH}\"; echo rc=$?", timeout=120)
    assert "rc=0" in out.stdout and "rc=139" not in out.stdout, out.stdout[-300:]
