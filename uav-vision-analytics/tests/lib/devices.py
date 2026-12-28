# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Which inference devices the host can really use, and a cameras file lowered to them.

A device node is not proof: a wedged NPU or a GPU without its driver still has one. The first question about a device is
answered by compiling a model on it inside the pipeline-server container, the way a pipeline would (once per run).
UAV_TEST_DEVICES=cpu,gpu limits the devices by hand.
"""

import copy
import glob
import os
from functools import lru_cache

from . import repo, stack

NODES = {"gpu": "/dev/dri/renderD*", "npu": "/dev/accel/accel*"}
MODEL = "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml"
GST_LAUNCH = "/opt/intel/dlstreamer/gstreamer/bin/gst-launch-1.0"


def allowed(device: str) -> bool:
    chosen = os.environ.get("UAV_TEST_DEVICES", "").strip().lower()
    return not chosen or device in {d.strip() for d in chosen.split(",")}


@lru_cache(maxsize=None)
def usable(device: str) -> bool:
    device = device.lower()
    if device == "cpu":
        return True
    if not allowed(device) or not glob.glob(NODES[device]):
        return False
    running, _ = stack.container_state(stack.DLSPS_CONTAINER)
    if not running or stack.docker_exec(stack.DLSPS_CONTAINER, "test", "-f", MODEL).returncode != 0:
        return True  # nothing to probe with: trust the node
    probe = stack.docker_exec(
        stack.DLSPS_CONTAINER,
        "timeout",
        "60",
        GST_LAUNCH,
        "-q",
        "videotestsrc",
        "num-buffers=3",
        "!",
        "video/x-raw,width=640,height=640,format=NV12",
        "!",
        "gvadetect",
        f"device={device.upper()}",
        f"model={MODEL}",
        "!",
        "fakesink",
        timeout=90,
    )
    return probe.returncode == 0


def vlm_model_present(device: str, model: str) -> bool:
    return (repo.VA / "resources/ov_models" / device / model / "openvino_language_model.xml").is_file()


def vlm_exported(model: str = "InternVL2-1B") -> bool:
    return any(vlm_model_present(device, model) for device in ("cpu", "gpu"))


def lowered(raw: dict) -> tuple[dict, list[str]]:
    """The cameras of a cameras file with every device the host cannot use replaced by the CPU.

    Captions are switched off for a camera whose VLM is not exported for the device it would use. Returns the file and
    what was changed, so a test can say what it ran.
    """
    raw = copy.deepcopy(raw)
    notes = []
    for camera in raw.get("cameras", []):
        detection = camera.setdefault("detection", {})
        if not usable(detection.get("device", "cpu")):
            notes.append(f"{camera['id']}: detection {detection.get('device')} -> cpu")
            detection["device"] = "cpu"
        captioning = camera.get("captioning")
        if captioning and captioning.get("enabled"):
            device = captioning.get("device", "gpu")
            if not usable(device):
                notes.append(f"{camera['id']}: captioning {device} -> cpu")
                device = captioning["device"] = "cpu"
            if not vlm_model_present(device, captioning.get("model", "InternVL2-1B")):
                notes.append(f"{camera['id']}: captioning off (no {captioning.get('model', 'InternVL2-1B')} for {device})")
                captioning["enabled"] = False
    return raw, notes
