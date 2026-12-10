# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""CU-50..: the benchmark script and the other helper scripts the guides tell users to run: their command lines."""
import os
import re
import subprocess

import pytest

from lib import repo

BENCH = repo.VA / "benchmark/calc_stream_density.sh"
ENV = {**os.environ, "NO_PROXY": "*", "no_proxy": "*"}


def run(*args, timeout=60):
    return subprocess.run(["bash", str(BENCH), *args], capture_output=True, text=True, timeout=timeout, env=ENV)


@pytest.mark.parametrize("script", [BENCH, repo.VA / "scripts/convert_video.sh", repo.VA / "scripts/update_device_gids.sh"], ids=lambda p: p.name)
def test_the_script_is_valid_bash(script):
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True).returncode == 0


def test_the_benchmark_help_lists_every_option_the_guides_use():
    out = run("--help")
    assert out.returncode == 0
    for option in ("--det-device", "--captioning", "--cap-device", "--cap-tokens", "--pipeline", "--target-fps", "--min-streams",
                   "--max-streams", "--streams", "--window", "--warmup", "--url", "--list-pipelines", "--no-hw-metrics"):
        assert option in out.stdout, option


@pytest.mark.parametrize("args", [["--bogus"], ["--target-fps"], ["--target-fps", "fast"], ["--min-streams", "-1"], ["--max-streams", "x"],
                                  ["--window", "1.5"], ["--warmup", "abc"], ["--metrics-interval", "soon"]])
def test_a_wrong_command_line_is_refused_with_a_message_and_starts_nothing(args):
    out = run(*args)
    assert out.returncode != 0
    assert "[ERROR]" in out.stdout + out.stderr and "Traceback" not in out.stdout + out.stderr


@pytest.mark.parametrize("option,expected", [("--det-device", "CPU|GPU|NPU"), ("--cap-device", "CPU|GPU")])
def test_the_device_choices_in_the_help_are_the_ones_the_application_supports(option, expected):
    assert f"{option} <{expected}>" in run("--help").stdout


def test_the_benchmark_commands_of_the_guide_use_options_the_script_has():
    import re
    guide = repo.guide("run-uav-benchmarks.md", "benchmarking").read_text(encoding="utf-8")
    commands = re.findall(r"^\./calc_stream_density\.sh(.*)$", guide, re.M)
    assert len(commands) >= 6, "the guide shows few benchmark commands"
    script = BENCH.read_text(encoding="utf-8")
    unknown = sorted({o for c in commands for o in re.findall(r"(?<!\S)(-{1,2}[A-Za-z][A-Za-z-]*)", c)
                      if not re.search(rf"(?:^|\|)\s*{re.escape(o)}(?:\||\))", script, re.M)})
    assert not unknown, unknown


def test_the_benchmark_without_a_reachable_server_says_so():
    """--list-pipelines against an address that does not answer exits 0 and prints nothing."""
    out = run("--url", "https://192.0.2.1", "--list-pipelines", timeout=90)
    assert out.returncode != 0 or out.stdout.strip() or out.stderr.strip(), "no message and exit code 0"


def test_the_benchmark_builds_the_dlsps_2_request():
    """The stream-density benchmark starts pipelines itself: the shape must be the one DLSPS 2.0 and camera_config.py use."""
    text = BENCH.read_text(encoding="utf-8")
    body = text[text.index("build_payload() {"):text.index("launch_streams() {")]
    assert "/home/pipeline-server/resources/videos/${video}" in body, "DLSPS 2.0 replaces the whole location: a full path is needed"
    assert "overlay_label: [$label]" in body
    assert "captioner_generation_config" in body and "captioner_max_new_tokens:" not in body and "mqtt_topic: $topic" in body and "rtsp_location: $location" in body and "destination" not in body.replace("# ", "")
    launcher = text[text.index("launch_streams() {"):text.index("wait_for_running() {")]
    assert ".instance_id" in launcher, "the start reply is {\"instance_id\": ...}"


def test_the_benchmark_payload_parameters_are_the_ones_the_pipelines_declare():
    import json
    from lib import va
    declared = set(va.pipeline_config("config-pymavlink")[1]["parameters"]["properties"])      # a captioning pipeline
    text = BENCH.read_text(encoding="utf-8")
    start = text.index("parameters: ({")
    body = text[start:text.index("else {} end))", start)]
    used = set(re.findall(r"\b([a-z_]+): ", body)) & {"video", "detection_model", "detection_instance_id", "overlay_label", "captioner_model_path",
                                                      "captioner_instance_id", "captioner_prompt", "captioner_generation_config", "mqtt_topic", "rtsp_location", "overlay_displ_cfg"}
    assert used and used <= declared, sorted(used - declared)
