<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Pipeline Reference — UAV Vision Analytics

## DL Streamer Pipeline Server Configuration

DL Streamer Pipeline Server reads `/home/pipeline-server/config.json` at startup.
Pipeline definitions use `"source": "gstreamer"` which registers them under the
`user_defined_pipelines` namespace.

**Critical schema rule:** Set variant names in the `"name"` field only — do NOT
add a `"version"` field. DL Streamer Pipeline Server maps the `name` to the pipeline version internally.
REST path and MQTT topic suffix are derived from the `name` field.

- Launch path: `POST /pipelines/user_defined_pipelines/{name}`
- Status:       `GET  /pipelines/{instance_id}/status`
- Delete:       `/pipelines/{instance_id}` (HTTP DELETE)

The POST reply is `{"instance_id": "<uuid>"}`: save the UUID (not an integer) for DELETE calls.

The **pipeline matrix** below is fixed and pre-generated into
`config-pymavlink.json` / `config-uavsdk.json` / `config-pymavlink-realsense.json` —
adding a camera is a `configs/cameras-*.yaml` edit, never a new pipeline definition
(see `references/CAMERAS.md`). Pipelines with a captioning branch
(`uav_object_detection_<det>_<vlm>`, `uav_camera_<det>_<vlm>`) are documented in
full in `references/CAPTIONING.md`; this file covers the detection-only shapes.

| Source | Captioning | Pipeline name pattern | `<det>` | `<vlm>` |
| --- | --- | --- | --- | --- |
| `video`/`rtsp` | off | `uav_object_detection_<det>` | cpu,gpu,npu | — |
| `video`/`rtsp` | on | `uav_object_detection_<det>_<vlm>` | cpu,gpu,npu | cpu,gpu |
| `device` (live camera) | off | `uav_camera_<det>` | cpu,gpu,npu | — |
| `device` (live camera) | on | `uav_camera_<det>_<vlm>` | cpu,gpu,npu | cpu,gpu |

---

## Pipeline GStreamer String Patterns

### File source (looped video, CPU)

```
multifilesrc location=/home/pipeline-server/resources/videos/gazebo.avi loop=true
! h264parse ! decodebin3
! gvadetect device=CPU name=detection model-instance-id=instcpu0
! gvapython module=/home/pipeline-server/gvapython/telemetry-overlay-pymavlink.py
            class=DrawDynamicText function=process_frame arg=["{{OVERLAY_NAME}}-CPU"]
! gvametaconvert add-empty-results=true name=metaconvert
! gvametapublish name=destination
! appsink name=appsink
```

### File source (GPU)

```
multifilesrc location=/home/pipeline-server/resources/videos/gazebo.avi loop=true
! h264parse ! decodebin3
! gvadetect device=GPU model-instance-id=instgpu0
            inference-region=full-frame inference-interval=1
            batch-size=1 nireq=1 ie-config="GPU_THROUGHPUT_STREAMS=1"
            threshold=0.4 name=detection
! gvapython module=/home/pipeline-server/gvapython/telemetry-overlay-pymavlink.py
            class=DrawDynamicText function=process_frame arg=["{{OVERLAY_NAME}}-GPU"]
! queue
! gvametaconvert add-empty-results=true name=metaconvert
! queue ! gvafpscounter
! appsink name=destination
```

### File source (NPU)

```
multifilesrc location=/home/pipeline-server/resources/videos/gazebo.avi loop=true
! h264parse ! decodebin3
! gvadetect device=NPU model-instance-id=instnpu0
            inference-region=full-frame inference-interval=1
            batch-size=1 nireq=4 threshold=0.4 name=detection
! gvapython module=/home/pipeline-server/gvapython/telemetry-overlay-pymavlink.py
            class=DrawDynamicText function=process_frame arg=["{{OVERLAY_NAME}}-NPU"]
! queue
! gvametaconvert add-empty-results=true name=metaconvert
! queue ! gvafpscounter
! appsink name=destination
```

### RealSense source (v4l2src, CPU)

Replace `multifilesrc...! h264parse ! decodebin3` with:
```
v4l2src device=/dev/video0
! video/x-raw,format=BGR,width=640,height=480,framerate=30/1
! videoconvert
```

### RTSP source (external camera or SDK, CPU)

Replace `multifilesrc...! h264parse ! decodebin3` with:
```
rtspsrc location={{RTSP_INPUT_URL}} latency=100
! rtph264depay ! h264parse ! decodebin3
```

### Captioning (any source, `_<vlm>` pipeline variants)

The video is split with a `tee`: one branch is throttled by `videorate` to one frame every 5 s, goes through `gvagenai`
and is published to MQTT by the pipeline's own `gvametapublish`; the other branch is detection, overlay and the RTSP
push. See `references/CAPTIONING.md` for the element breakdown, parameters and model requirements.
Never hand-build this part when `camera_config.py` already derives the correct `_<vlm>` pipeline name for a
captioning-enabled camera.

```
... ! decodebin3 ! identity sync=true ! tee name=split allow-not-linked=true
split. ! queue leaky=downstream max-size-buffers=2 ! videorate drop-only=true ! video/x-raw,framerate=1/5 ! videoscale ! videoconvert
       ! video/x-raw,format=BGRA,width=[1,896],height=[1,448]
       ! gvagenai name=captioner model-instance-id=instvlm_cpu model-path=.../ov_models/<cpu|gpu>/InternVL2-1B device=CPU|GPU
                  prompt="..." chunk-size=1 generation-config="max_new_tokens=50,num_beams=1,do_sample=false,..." frame-rate=0 metrics=true
       ! gvametaconvert add-empty-results=true ! gvametapublish name=mqtt_publisher method=mqtt address=broker:1883 ! fakesink sync=false
split. ! queue ! gvadetect name=detection ... ! queue ! gvametaconvert name=metaconvert
       ! gvametapublish name=destination method=file ! queue ! gvapython name=overlay ... ! gvafpscounter ! gvawatermark name=watermark displ-cfg=thickness=6
       ! videoconvert ! vah264enc name=encoder bitrate=10000 rate-control=cbr ... (key-int-max comes from gop_size)
       ! h264parse ! rtspclientsink name=rtsp_sink protocols=tcp location=rtsp://mediamtx:8555/<path>
```

Every pipeline ends in its own encoder and `rtspclientsink` (no `appsink`): the image's built-in RTSP chain
(`destination.frame`) cannot set the bitrate or the keyframe interval. The caption topic is the `mqtt_topic` parameter.

---

## config.json Structure

```json
{
    "config": {
        "pipelines": [
            {
                "name": "{{PIPELINE_PREFIX}}_cpu",
                "source": "gstreamer",
                "queue": {
                    "max_size_bytes": 20000000
                },
                "pipeline": {
                    "template": "{{GSTREAMER_STRING_CPU}}",
                    "parameters": {
                        "detection-properties": {
                            "element": {
                                "name": "detection",
                                "format": "element-properties"
                            }
                        }
                    }
                }
            },
            {
                "name": "{{PIPELINE_PREFIX}}_gpu",
                ...GPU variant...
            },
            {
                "name": "{{PIPELINE_PREFIX}}_npu",
                ...NPU variant...
            }
        ]
    }
}
```

For RealSense pipelines, use `{{PIPELINE_PREFIX}}_realsense_cpu` etc.
For UAVSDK nadir/forward/rear, use `nadir_camera_rtsp_cpu`, `forward_camera_rtsp_gpu`,
`rear_camera_rtsp_npu`.

---

## REST API — Starting Pipelines

### RTSP sink (pymavlink mode)

> `dlstreamer-pipeline-server` no longer publishes a host port directly — it is reached through
> the `nginx` reverse proxy on `https://<HOST_IP>/` (self-signed cert; plain HTTP on port 80
> redirects to HTTPS). Use `curl -k` to skip certificate verification.

```bash
INSTANCE_ID=$(curl -k -s -X POST \
  https://<HOST_IP>/pipelines/user_defined_pipelines/{{PIPELINE_PREFIX}}_cpu \
  -H "Content-Type: application/json" \
  -d '{
    "destination": {
      "metadata": {"type": "file", "path": "/home/pipeline-server/resources/results.jsonl", "format": "json-lines"}
    },
    "parameters": {
      "detection_model": "/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml",
      "rtsp_location": "rtsp://mediamtx:8555/{{RTSP_PATH}}"
    }
  }' | python3 -c "import sys,json; print(json.load(sys.stdin)['instance_id'])")
echo "Instance ID: $INSTANCE_ID"
```

### Stopping a pipeline

```bash
curl -k -X DELETE https://<HOST_IP>/pipelines/${INSTANCE_ID}
```

### Checking pipeline status

```bash
curl -k -s https://<HOST_IP>/pipelines/${INSTANCE_ID}/status | python3 -m json.tool
```

### Listing all registered pipelines

```bash
curl -k -s https://<HOST_IP>/pipelines
```

---

## Model Path Inside Container

The model must be present at:
```
/home/pipeline-server/resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml
```

The `resources/` directory is bind-mounted into the container:
```yaml
volumes:
  - "./resources:/home/pipeline-server/resources"
```

---

## RTSP Output

Annotated streams are served by DL Streamer Pipeline Server on port `8555`. The path is the
`frame.path` value from the REST POST body:
- `rtsp://<host-ip>:8555/{{RTSP_PATH}}`

For UAVSDK three-camera setup:
- `rtsp://<host-ip>:8555/nadir`
- `rtsp://<host-ip>:8555/forward`
- `rtsp://<host-ip>:8555/rear`

---

## Inference Notes

- **YOLO11s FP16** is the default model. Pin `ultralytics==8.4.67` for export
  (newer versions use a CumSum-based detection head that fails on GPU/NPU OpenVINO plugins).
- CPU: `model-instance-id=instcpu0`; GPU: `instgpu0`; NPU: `instnpu0`
- GPU adds: `ie-config="GPU_THROUGHPUT_STREAMS=1"`, `batch-size=1`, `nireq=1`
- NPU adds: `nireq=4` (required for NPU parallelism)
- `threshold=0.4` is recommended (default 0.5 can miss small aerial objects)
- Enable NPU: add `ZE_ENABLE_ALT_DRIVERS=libze_intel_npu.so` environment variable
