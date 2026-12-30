# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Image tags and ports are the same in every file that states them."""

import re
from functools import lru_cache

from lib import docs, repo

TAG = r"(\d{4}\.\d+\.\d+(?:-[A-Za-z0-9][\w.-]*)?)(?![\w.*-])"
DLSPS_TAG = re.compile(r"dlstreamer-pipeline-server:" + TAG)
METRICS_TAG = re.compile(r"intel/metrics-manager:" + TAG)
VSS_IMAGE_TAG = re.compile(r"(?:pipeline-manager|video-search|multimodal-dataprep|multimodal-embedding-serving|vector-retriever-vdms):" + TAG)
TEXT_SUFFIXES = {".md", ".py", ".sh", ".yml", ".yaml", ".json", ".conf", ".mk", ".txt", ".env", ".example", ""}


@lru_cache(maxsize=1)
def _corpus():
    """(path, line number, line) of every text line of the UAV application and the ground station (no models, caches or binaries)."""
    return [
        (path, n, line)
        for component in repo.COMPONENTS.values()
        for path, content in repo.text_files(component)
        if path.suffix.lower() in TEXT_SUFFIXES
        for n, line in enumerate(content.splitlines(), 1)
    ]


def _found(regex):
    return [(path, n, m.group(1), line) for path, n, line in _corpus() for m in regex.finditer(line)]


def _where(items):
    return "\n".join(f"  {docs.relative(p)}:{n}: {value}" for p, n, value, _ in items)


# ── image tags ────────────────────────────────────────────────────────────────


def _dlsps_tag():
    image = repo.env_keys(repo.VA / ".env.example")["DLSTREAMER_PIPELINE_SERVER_IMAGE"]
    return image.rsplit(":", 1)[1]


def test_dlsps_tag_is_the_same_everywhere():
    """Compose, .env.example, scripts and guides all name the DLSPS tag of .env.example."""
    tag = _dlsps_tag()
    seen = _found(DLSPS_TAG)
    assert any(p.name == ".env.example" for p, *_ in seen), "the DLSPS tag search no longer finds .env.example"
    wrong = [item for item in seen if item[2].removesuffix("-pymavlink") != tag]
    assert not wrong, f".env.example says {tag}, but:\n{_where(wrong)}"


def test_dlsps_tag_is_a_release_candidate_or_release_of_the_suite_version():
    tag = _dlsps_tag()
    assert re.fullmatch(r"\d{4}\.\d+\.\d+-ubuntu24(-rc\d+)?", tag), f"unexpected DLSPS tag format {tag}"


def test_metrics_manager_tag_is_the_same_everywhere():
    seen = _found(METRICS_TAG)
    tags = {v for _, _, v, _ in seen}
    assert len(tags) == 1, f"several metrics-manager tags:\n{_where(seen)}"


def test_vss_tag_default_matches_env_example():
    env = repo.env_keys(repo.GS / ".env.example")
    compose = repo.text(repo.GS / "docker-compose-vss.yml")
    defaults = set(re.findall(r"\$\{VSS_TAG:-([^}]+)\}", compose))
    assert defaults == {env["VSS_TAG"]}, f"compose default {defaults} != .env.example {env['VSS_TAG']}"


def test_vss_tag_in_guides_matches_env_example():
    tag = repo.env_keys(repo.GS / ".env.example")["VSS_TAG"]
    seen = _found(VSS_IMAGE_TAG)
    wrong = [item for item in seen if item[2] != tag]
    assert not wrong, f"VSS_TAG is {tag}, but:\n{_where(wrong)}"


def test_all_images_belong_to_the_same_release_line():
    """DLSPS, metrics-manager and VSS carry the same YYYY.N.N base version."""
    bases = {
        "dlsps": re.match(r"\d+\.\d+\.\d+", _dlsps_tag()).group(0),
        "vss": re.match(r"\d+\.\d+\.\d+", repo.env_keys(repo.GS / ".env.example")["VSS_TAG"]).group(0),
    }
    for _, _, value, _ in _found(METRICS_TAG):
        bases["metrics-manager"] = re.match(r"\d+\.\d+\.\d+", value).group(0)
    assert len(set(bases.values())) == 1, bases


# ── ports ─────────────────────────────────────────────────────────────────────


def _published(component, name, service, container_port, proto="tcp"):
    env = repo.env_keys(repo.COMPONENTS[component] / ".env.example")
    return {
        hp
        for svc, _ip, hp, cp, pr in repo.published_ports(repo.COMPONENTS[component] / name, env)
        if svc == service and cp == str(container_port) and pr == proto
    }


def test_va_nginx_publishes_the_documented_ports():
    env = repo.env_keys(repo.VA / ".env.example")
    got = {hp for svc, _ip, hp, _cp, pr in repo.published_ports(repo.VA / "docker-compose-pymavlink.yml", env) if svc == "nginx" and pr == "tcp"}
    assert got == {"80", "443", "8555", "1883"}


def test_va_publishes_mavlink_udp_for_qgroundcontrol():
    assert _published("va", "docker-compose-pymavlink.yml", "mavlink-router", 14551, "udp") == {"14551"}
    router = repo.text(repo.VA / "configs/mavlink-router/main.conf")
    assert re.search(r"\[UdpEndpoint qgc\][^\[]*Port=14551", router, re.S), "mavlink-router has no qgc endpoint on 14551"


def test_ground_station_defaults_point_at_the_ports_nginx_publishes():
    """The GS reaches the UAV host on 443 (REST), 1883 (MQTT) and 8555 (RTSP) in .env.example, compose and code."""
    nginx = {hp for _s, _i, hp, _c, _p in repo.published_ports(repo.VA / "docker-compose-pymavlink.yml", {}) if _s == "nginx"}
    expected = {"VIZ_REMOTE_HTTPS_PORT": "443", "VIZ_REMOTE_MQTT_PORT": "1883", "VIZ_REMOTE_RTSP_PORT": "8555"}
    assert set(expected.values()) <= nginx
    env = repo.env_keys(repo.GS / ".env.example")
    compose = repo.text(repo.GS / "docker-compose.yml")
    backend = repo.text(repo.GS / "backend/main.py")
    code = {"VIZ_REMOTE_HTTPS_PORT": "REMOTE_HTTPS_PORT", "VIZ_REMOTE_MQTT_PORT": "REMOTE_MQTT_PORT", "VIZ_REMOTE_RTSP_PORT": "REMOTE_RTSP_PORT"}
    for var, port in expected.items():
        assert env[var] == port, f".env.example {var}={env[var]}"
        assert f"${{{var}:-{port}}}" in compose, f"docker-compose.yml default of {var}"
        assert re.search(rf'os\.environ\.get\("{code[var]}", "{port}"\)', backend), f"backend default of {code[var]}"


def test_nginx_upstreams_match_the_pipeline_server_ports():
    compose = repo.load_yaml(repo.VA / "docker-compose-pymavlink.yml")
    env = {e.split("=", 1)[0]: e.split("=", 1)[1] for e in compose["services"]["dlstreamer-pipeline-server"]["environment"] if "=" in e}
    text = repo.text(repo.VA / "configs/nginx/nginx-pymavlink.conf")
    assert f"server dlstreamer-pipeline-server:{env['REST_SERVER_PORT']};" in text, "REST upstream"
    assert f"proxy_pass dlstreamer-pipeline-server:{env['RTSP_PORT']};" in text, "RTSP passthrough"


def test_mqtt_broker_the_pipelines_publish_to_is_the_one_nginx_forwards():
    compose = repo.load_yaml(repo.VA / "docker-compose-pymavlink.yml")
    env = dict(e.split("=", 1) for e in compose["services"]["dlstreamer-pipeline-server"]["environment"] if "=" in e)
    nginx = repo.text(repo.VA / "configs/nginx/nginx-pymavlink.conf")
    assert env["MQTT_HOST"] in compose["services"] and f"proxy_pass {env['MQTT_HOST']}:{env['MQTT_PORT']};" in nginx
    assert "listener " + env["MQTT_PORT"] in repo.text(repo.VA / "configs/mosquitto/mosquitto.conf")
