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

DL Streamer Pipeline Server 2.0 does not template the pipeline string. A request parameter replaces **one
property of one named element**: each parameter says which one in its `element` field.

```json
{
  "name": "uav_object_detection_cpu",
  "source": "gstreamer",
  "queue_maxsize": 50,
  "pipeline": "multifilesrc name=source location=/home/pipeline-server/resources/videos/uav_sample_front.avi loop=true ! h264parse ! decodebin3 ! ... ! gvadetect device=CPU name=detection model=... threshold=0.4 ... ! gvawatermark name=watermark ! videoconvert ! vah264enc name=encoder ... ! h264parse ! rtspclientsink name=rtsp_sink protocols=tcp location=rtsp://mediamtx:8555/...",
  "parameters": {
    "type": "object",
    "properties": {
      "video": {"type": "string", "pattern": "^/home/pipeline-server/resources/videos/[A-Za-z0-9_.-]+\\.(avi|mp4|mkv|ts)$",
                "default": "/home/pipeline-server/resources/videos/uav_sample_front.avi",
                "element": {"name": "source", "property": "location"}},
      "detection_model": {"type": "string", "pattern": "^/home/pipeline-server/resources/models/(?!.*\\.\\.)[A-Za-z0-9_./-]+\\.xml$",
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
| `pipeline` | The GStreamer string, with the defaults written in. A start request appends `property=value` to the element named in a parameter's `element` (the last value wins). The pipeline ends in its own encoder and `rtspclientsink` (and a captioning pipeline publishes its own MQTT messages): it has no `appsink`, because the image's built-in RTSP chain (`destination.frame`) cannot set the bitrate or the keyframe interval, and a duplicate property such as `file-path` cannot be set twice. |
| `parameters` | The overridable values, each with its target `element` (`name` of a named element, `property`). Anything in the string that no parameter points at is fixed and can only be changed by editing this file. **DLSPS 2.0 does not check a value against `pattern` or the bounds**: it inserts the text as written, so values must come from the camera file, which validates them. |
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
| `vah264enc` | `bitrate` (kbit/s), `rate-control`; `key-int-max` | The RTSP stream's bitrate (10000 kbit/s, edit it here) and keyframe interval: the parameter `gop_size` (the camera manager sends 15). Do not bake `key-int-max` into the string: the encoder keeps the first value it gets. The VA-API hardware encoder keeps the CPU free; `rtspclientsink` pushes over TCP, because lost UDP packets corrupt the picture under load. |
| `gvawatermark` | `displ-cfg=thickness=6` | Detection box line width (1-10): the parameter `overlay_displ_cfg`. |
| `gvagenai` | `device=` | Where the VLM runs; kept in step with the pipeline name. |

Validate a hand-edited string with `gst-launch-1.0` (the defaults are real values) before putting it in the file.
The server checks a new pipeline when it starts, not when the config is loaded.

## Add or change a parameter

Give the element you want to set a `name=<element>` in the string (it must appear once), then add an entry to
`parameters.properties` with a `type`, a `default`, a `pattern` or `minimum`/`maximum` that documents the valid values,
and the target `element`:

```json
"detection_threshold": {"type": "string", "pattern": "^0\\.[0-9]{1,2}$", "default": "0.4",
                        "element": {"name": "detection", "property": "threshold"}}
```

Callers set it under `parameters` in the start request
([Manage Pipelines — Start a pipeline](./manage-pipelines.md#start-a-pipeline)).
To make the camera file set it too, extend `scripts/camera_config.py` (`build_plan()` builds the request from the
camera's fields and validates what it sends).

A value that is one whole property is all a parameter can set: a number inside a composite string (the token limit
inside `generation-config`) needs the whole string as the parameter, and a caps filter needs a `capsfilter name=...`
element so its `caps` property can be set.

## The parameters schema

The shipped pipelines expose:

| Pipeline family | Parameters |
| --- | --- |
| `uav_object_detection_<det>` (pymavlink) | `video` (full container path), `detection_model`, `detection_instance_id`, `overlay_label` (a one-item list), and for the output `rtsp_location`, `gop_size`, `overlay_displ_cfg`, `overlay` (`{"overlay":false}` hides the boxes and the telemetry text), `detection_log_path` |
| `uav_object_detection_<det>` (uavsdk) | `rtsp_url`, `detection_model`, `detection_instance_id`, `overlay_label` |
| `uav_object_detection_<det>_<vlm>` | the above plus `captioner_model_path`, `captioner_instance_id`, `captioner_prompt` (with literal quotes), `captioner_generation_config`, `mqtt_topic` |
| `uav_camera_<det>[_<vlm>]` | as the file-source pipelines, with `device` and `camera_caps` (size and frame rate) instead of `video` |

The schema documents what is valid. DLSPS 2.0 does not enforce it, so a REST caller can send any text: the
camera file parser (`scripts/camera_config.py`) is the check for everything the application sends.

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
