<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Modify Pipelines

A pipeline is a GStreamer launch string plus a JSON Schema that says which
parts of it may be overridden per start request. They are defined in
`configs/config-pymavlink.json` (standalone mode) and
`configs/config-uavsdk.json` (UAV Mission Compute SDK mode), each mounted
into the container as `/home/pipeline-server/config.json`. This page shows
how to change an element's properties, expose a new parameter, or add a
pipeline. To start/stop/check pipelines, see
[Manage Pipelines](./manage-pipelines.md).

## Anatomy of a pipeline entry

A start request reaches the string in two ways: **inline**, as `{{ parameters.<name> }}` (a number or a word without
spaces, quotes or `!`), or as **one whole property of one named element**, which the parameter names in its `element` field
(for text with spaces, such as the prompt). A parameter that a request omits takes the `default` of its schema.

```json
{
  "name": "uav_object_detection_cpu",
  "source": "gstreamer",
  "queue_maxsize": 50,
  "pipeline": "multifilesrc location=/home/pipeline-server/resources/videos/{{ parameters.video }} loop=true ! h264parse ! decodebin3 ! ... ! gvadetect device=CPU name=detection threshold=0.4 ... ! gvametapublish name=destination method=file file-path=/dev/null ! queue ! gvafpscounter ! appsink name=appsink sync=false",
  "parameters": {
    "type": "object",
    "properties": {
      "video": {"type": "string", "pattern": "^[A-Za-z0-9_.-]+\\.(avi|mp4|mkv|ts)$", "default": "uav_sample_front.avi"},
      "detection_model": {"type": "string", "pattern": "^/home/pipeline-server/resources/models/[A-Za-z0-9_./-]+\\.xml$",
                          "default": "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
                          "element": {"name": "detection", "property": "model"}}
    }
  },
  "auto_start": false
}
```

| Field | Meaning |
| --- | --- |
| `name` | Identifier used in the REST path and derived by the camera file from each camera's devices (see [naming](#pipeline-naming)). |
| `pipeline` | The GStreamer string. The pipeline ends in `appsink name=appsink`, which the server replaces with the encoder and RTSP sink of the request's `destination.frame` (overlay, bitrate and keyframe interval are request fields); a value that a request sets for a named element replaces the one written in the string, as in 1.0. A captioning pipeline publishes its own MQTT messages. |
| `parameters` | JSON Schema of the overridable values. Anything in the string that no parameter reaches is fixed and can only be changed by editing this file. The server does not enforce `pattern` and the numeric limits: it refuses only an inline value with spaces, quotes or `!`, so a request can send any other text and the camera file parser validates what the application sends. |
| `auto_start` | Always `false` here — pipelines are started by the manager or the REST API, never when the container starts. |

## Pipeline naming

The camera file never names a pipeline; `scripts/camera_config.py` derives
it from each camera's source and devices:

| Source | Captioning | Pipeline | Config file |
| --- | --- | --- | --- |
| `video:` file or `rtsp:` stream | off | `uav_object_detection_<det>` | both |
| `video:` file or `rtsp:` stream | on | `uav_object_detection_<det>_<vlm>` | both |
| `device:` live camera | off | `uav_camera_<det>` | pymavlink (`npu` shipped; CPU/GPU in `config-pymavlink-realsense.json`) |
| `device:` live camera | on | `uav_camera_<det>_<vlm>` | same |

`<det>` is `cpu`/`gpu`/`npu`, `<vlm>` is `cpu`/`gpu`. The device is baked
into each string's `gvadetect device=` / `gvagenai device=`, which is why
there is one pipeline per combination. `config-uavsdk.json` holds the same
nine `uav_object_detection_*` names with an `rtspsrc` source and an
`rtsp_url` parameter instead of `video`.

## Change an element's property

Edit the `pipeline` string, then recreate the container so the file is
re-read (edits never apply to running pipelines):

```bash
make pymav-down && make pymav-up      # or make uavsdk-down && make uavsdk-up
make start-rtsp
```

Properties commonly worth tuning:

| Element | Property | Effect |
| --- | --- | --- |
| `gvadetect` | `threshold=0.4` | Confidence cutoff for keeping a detection. Lower it if a different model produces no boxes. |
| `gvadetect` | `inference-interval=1` | Run detection every Nth frame to trade latency for throughput. |
| `gvadetect` | `ie-config="CPU_THROUGHPUT_STREAMS=2"` (CPU pipelines) | Parallel inference streams on the CPU. |
| `videorate` (caption branch) | `framerate=1/5` | How often a frame is sent to the VLM: one every 5 s by default (`gvagenai` itself takes every frame it gets, `frame-rate=0`). Captions slower than this interval fall behind. |
| `destination.frame` (request) | `overlay`, `overlay-properties`, `encode-bitrate`, `encode-gop-size` | The RTSP stream is made by the server from the request: overlay on or off (`false` hides the boxes and the telemetry text), box line width (`{"thickness": 6}`, 1-10), bitrate in bit/s (the camera file sends 10 Mbit/s) and keyframe interval (every 15 frames: VSS and the ground station relay wait for a keyframe when they open a stream). The encoder is the software `openh264enc`. |
| `gvagenai` | `device=` | Where the VLM runs; kept in step with the pipeline name. |

Validate a hand-edited string with `gst-launch-1.0` (with real values for the parameters) before putting it in the file.
The server checks a new pipeline when it starts, not when the config is loaded.

## Add or change a parameter

Add an entry to `parameters.properties` with a `type`, a `default`, and a `pattern` or `minimum`/`maximum` that documents the
valid values, then reach the string in one of two ways. **Inline**, for a number or a word without spaces or quotes: write
`{{ parameters.<name> }}` where the value goes (`framerate={{ parameters.camera_fps }}/1`). **As an element property**, for any other
text: give the element a `name=<element>` (it must appear once) and add the target to the entry:

```json
"detection_threshold": {"type": "string", "pattern": "^0\\.[0-9]{1,2}$", "default": "0.4",
                        "element": {"name": "detection", "property": "threshold"}}
```

A value that a request sets replaces the one in the string, so `threshold=0.4` of `gvadetect` may stay as the fallback.

Callers set it under `parameters` in the start request
([Manage Pipelines — Start a pipeline](./manage-pipelines.md#start-a-pipeline)).
To make the camera file set it too, extend `scripts/camera_config.py`
(`build_plan()` builds the request from the camera's fields and validates what it sends).

## The parameters schema

The shipped pipelines expose:

| Pipeline family | Parameters |
| --- | --- |
| `uav_object_detection_<det>` (pymavlink) | `video` (file name), `detection_model`, `detection_instance_id`, `overlay_label` (a one-item list) |
| `uav_object_detection_<det>` (uavsdk) | `rtsp_url` instead of `video`, otherwise as above |
| `uav_object_detection_<det>_<vlm>` | the above plus `captioner_model_path`, `captioner_instance_id`, `captioner_prompt`, `captioner_max_new_tokens`, `mqtt_topic`, `mqtt_address` |
| `uav_camera_<det>[_<vlm>]` | as the file-source pipelines, with `device`, `camera_width`, `camera_height` and `camera_fps` instead of `video` |

The schema documents what is valid. The server does not enforce it, so a REST caller can send any text the inline rule allows: the
camera file parser (`scripts/camera_config.py`) is the check for everything the application sends. The stream, the
overlay and the detection log are request fields (`destination`), not parameters.

## Add a pipeline

1. Copy the closest entry in the config file and give it a unique `name`.
2. Edit the string and schema. For a new device/VLM combination keep the
   naming convention above so the camera file can select it without any
   code change; a live-camera CPU/GPU pipeline can be copied verbatim from
   `configs/config-pymavlink-realsense.json`.
3. Recreate the container (`make pymav-down && make pymav-up`).
4. `make check-cameras` lists any camera whose derived pipeline name is not
   in the file. A pipeline with a name outside the convention is reachable
   only through the REST API.

## Troubleshooting

An edit that has no effect, a container that restarts after an edit,
`pipeline ... is not in the pipeline server's config.json` from
`make check-cameras`, and `gst_parse_error: no element ...` are covered in
[Troubleshooting — Pipelines](../../troubleshooting.md#pipelines).
