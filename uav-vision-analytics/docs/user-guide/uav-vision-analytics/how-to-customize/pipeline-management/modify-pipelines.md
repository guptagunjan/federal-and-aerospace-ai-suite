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
  "pipeline": "multifilesrc name=source loop=true ! h264parse ! decodebin3 ! ... ! gvadetect device=CPU name=detection threshold=0.4 ... ! gvawatermark name=watermark ! videoconvert ! vah264enc name=encoder bitrate=10000 key-int-max=15 ... ! h264parse ! rtspclientsink name=rtsp_sink protocols=tcp",
  "parameters": {
    "type": "object",
    "properties": {
      "video": {"type": "string", "pattern": "^/home/pipeline-server/resources/videos/[A-Za-z0-9_.-]+\\.(avi|mp4|mkv|ts)$",
                "element": {"name": "source", "property": "location"}},
      "detection_model": {"type": "string", "pattern": "^/home/pipeline-server/resources/models/[A-Za-z0-9_./-]+\\.xml$",
                          "element": {"name": "detection", "property": "model"}}
    }
  },
  "auto_start": false
}
```

| Field | Meaning |
| --- | --- |
| `name` | Identifier used in the REST path and derived by the camera file from each camera's devices (see [naming](#pipeline-naming)). |
| `pipeline` | The GStreamer string. A start request appends `property=value` to the element named in a parameter's `element`, so a value that a request sets is **not** written in the string (a property set twice is not reliable: for some elements the first value wins). The pipeline ends in its own encoder and `rtspclientsink` and has no `appsink`: the image's built-in RTSP chain (`destination.frame`) cannot set the bitrate or the keyframe interval. A captioning pipeline publishes its own MQTT messages. |
| `parameters` | The overridable values, each with its target `element` (`name` of a named element, `property`). Anything in the string that no parameter points at is fixed and can only be changed by editing this file. **DLSPS 2.0 does not check a value against `pattern` and does not apply a `default`**: it inserts the text as written, so a request must send every value the pipeline needs; the camera file sends them and validates them. |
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
| `vah264enc` | `bitrate` (kbit/s), `rate-control`, `key-int-max` | The RTSP stream's bitrate (10000 kbit/s) and keyframe interval (every 15 frames: VSS and the ground station relay wait for a keyframe when they open a stream); both are written in the string. The VA-API hardware encoder keeps the CPU free; `rtspclientsink` pushes over TCP, because lost UDP packets corrupt the picture under load. |
| `gvawatermark` | `displ-cfg` | Box line width (`thickness=6`, 1-10) and what is drawn: the parameter `overlay_displ_cfg`; `show-roi=none` draws no region at all, which is how `overlay: false` of the camera file hides the boxes and the telemetry text. |
| `gvagenai` | `device=` | Where the VLM runs; kept in step with the pipeline name. |

Validate a hand-edited string with `gst-launch-1.0` (with real values for the parameters) before putting it in the file.
The server checks a new pipeline when it starts, not when the config is loaded.

## Add or change a parameter

Give the element you want to set a `name=<element>` in the string (it must appear once), then add an entry to
`parameters.properties` with a `type`, a `default`, a `pattern` or `minimum`/`maximum` that documents the valid values,
and the target `element`:

```json
"detection_threshold": {"type": "string", "pattern": "^0\\.[0-9]{1,2}$",
                        "element": {"name": "detection", "property": "threshold"}}
```

Take the property out of the string (here `threshold=0.4` of `gvadetect`): a request value is appended, and a property
that is set twice is not reliable.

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
| `uav_object_detection_<det>` (pymavlink) | `video` (full container path), `detection_model`, `detection_instance_id`, `overlay_label` (a one-item list), and for the output `rtsp_location`, `overlay_displ_cfg` (`thickness=6`; `,show-roi=none` hides the boxes and the telemetry text), `detection_log_path` |
| `uav_object_detection_<det>` (uavsdk) | `rtsp_url` instead of `video`, otherwise as above |
| `uav_object_detection_<det>_<vlm>` | the above plus `captioner_model_path`, `captioner_instance_id`, `captioner_prompt`, `captioner_generation_config`, `mqtt_topic`, `mqtt_address` |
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
