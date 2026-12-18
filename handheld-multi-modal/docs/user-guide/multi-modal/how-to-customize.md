<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Customize the Handheld Multi-Modal application: change the detector device, swap the detector model, tune the assistant, describe cameras, and set mission document limits.
   :keywords: Handheld Multi-Modal, customization, detector model, DLSPS_CONFIG_VARIANT, prompt template, evidence priority classes, mission limits
```
hide_directive-->

# How to Customize

This page shows how to adapt the Handheld Multi-Modal application to your deployment: which
device runs the detector, which model it uses, how cameras and the assistant are configured,
how alerts are spoken, and how large mission documents may be.

Every change is an edit to a configuration file under `config/`; no code changes are needed.
Restart the application with `make demo-up` (or `make up`) after editing a file, unless a
section says otherwise. The Backend checks its configuration at startup and stops with an
error that names the invalid value; it never falls back to another value. For starting,
stopping, and checking the application, see [Lifecycle and Troubleshooting](lifecycle-and-troubleshooting.md).

## Where Settings Live

| To change | Edit | Section |
| --- | --- | --- |
| Detector device and model | `config/dlsps/`, `config/model-download/` | [Detector](#change-the-detector-device) |
| Language, embedding, and reranker devices; prompt template | `config/chatqna/config.yaml` | [Assistant](#tune-the-assistant) |
| Cameras, camera descriptions, network camera access | `config/backend/backend.yaml` | [Cameras](#configure-cameras) |
| Evidence ordering, track and history behavior | `config/backend/backend.yaml` | [Evidence and History](#tune-evidence-and-history) |
| Alert tools, spoken voice and acknowledgement | `config/backend/backend.yaml` | [Alerts and Speech](#configure-alerts-and-speech) |
| Mission document limits | `config/backend/backend.yaml` | [Mission Documents](#set-mission-document-limits) |

Settings in `config/backend/backend.yaml` override the Backend defaults. The Whisper-medium
speech-to-text model and its GPU placement are fixed by the application and cannot be changed.

## Change the Detector Device

The detector runs on the NPU by default. Set `DLSPS_CONFIG_VARIANT` to `cpu`, `gpu`, or `npu`
to select the matching pipeline configuration in `config/dlsps/`. Recreate the DL Streamer
Pipeline Server container to apply it; a plain restart keeps the previous configuration:

```bash
DLSPS_CONFIG_VARIANT=gpu docker compose -f compose/handheld-multi-modal.yaml up -d --force-recreate dlsps
```

The Backend follows the selected configuration, so no other setting needs to change.

## Swap the Detector Model

1. Update the download request in `config/model-download/yolo26s.json`.
2. Update `config/dlsps/detector-profile.json`: `pipeline_model`, the approved XML/BIN digests
   in `artifact_sets`, and the ordered `classes`.
3. Update the model path in each `config/dlsps/*/config.json`.
4. Record the model source and license in `third-party-components.spdx`.
5. Restart. The Backend refuses to start if the pipeline model path, IR digests, or exported
   class metadata disagree with the profile.

## Configure Cameras

Cameras come from two places:

- **Console cameras** are added, renamed, and removed in the **Cameras** panel and persist
  across restarts. See [How to Use](how-to-use.md#adding-and-removing-cameras).
- **Deployment cameras** are the `streams` list in `config/backend/backend.yaml` and are
  applied on every start. To add one, add an entry and an RTSP publisher; no MediaMTX, proxy,
  or UI change is needed. In the console, a deployment camera can be renamed but not turned
  off or removed.

```yaml
streams:
  - stream_id: cam3
    display_name: Gate
    sort_order: 2
    enabled: true
    description: Main gate, covers the road and the parking area; blind spot behind the barrier.
```

`description` is optional. It tells the assistant where the camera is and what it covers. Omit
details you do not know; the assistant then says the coverage is not configured instead of
guessing. There is no camera limit, but each enabled camera runs its own pipeline, so the
capacity of the device is the practical limit.

A network camera added in the console must use an address allowed by `camera_source_allow`, a
list of CIDR ranges and exact hostnames. The default allows the three private IPv4 ranges
(RFC 1918). Loopback, link-local, multicast, and unspecified addresses are always refused.

## Tune the Assistant

| Change | Edit |
| --- | --- |
| Chat prompt template | `PROMPT_TEMPLATE` in `config/chatqna/config.yaml` |
| Device for the language model, embeddings, and reranker | `LLM_DEVICE`, `EMBEDDING_DEVICE`, `RERANKER_DEVICE` under `device_settings` in `config/chatqna/config.yaml` |
| Qualities the detector cannot judge | `unsupported_concept_terms` in `config/backend/backend.yaml` |

The prompt template must keep the `{context}` and `{question}` placeholders. The Backend reads
the end of the template to find where the answer starts, so changing the chat format does not
require any other change.

The detector reports object classes, not qualities such as "armed" or "suspicious". A question
that names a listed quality is declined with an explanation instead of being answered as if
the detector had checked it. Entries are regular expressions, so add terms that match how your
operators phrase their questions.

## Tune Evidence and History

| Change | Edit in `config/backend/backend.yaml` |
| --- | --- |
| Classes listed first in the evidence view | `evidence_priority_classes` |
| How far back the assistant answers history questions | `history_retention_seconds` (default `604800`, seven days) |
| Observations needed before a track is stored, shown, and alerted on | `min_track_observations` (default `3`) |
| Silence that closes a track | `track_timeout_seconds` (default `14`) |

Priority classes only change the order of the unfiltered evidence view. Nothing is hidden, and
every class stays counted and filterable.

A higher `min_track_observations` filters out brief, spurious detections but delays the first
alert for a real object. Observations arrive up to about five seconds after the frame is
captured, so keep `track_timeout_seconds` well above that delay.

## Configure Alerts and Speech

Create alert rules in the console; see [How to Use](how-to-use.md#rules). These settings
control how alerts are dispatched and spoken:

| Change | Edit in `config/backend/backend.yaml` |
| --- | --- |
| Alert Agent tools run for every alert | `alert_tools` (default `log_alert`) |
| Spoken voice | `tts_voice`, a voice name reported by the Text To Speech service at `GET /v1/model-info` |
| Phrase spoken when a voice question is transcribed | `speech_ack_text`; an empty value disables it |
| Pause after a spoken alert before the next one is spoken | `alert_speech_floor_seconds` (default `3`) |

To move text-to-speech between CPU and GPU, use `make speech-device`; see
[Lifecycle Commands](lifecycle-and-troubleshooting.md#lifecycle-commands).

## Set Mission Document Limits

Mission documents are limited by three settings in `config/backend/backend.yaml`:

| Setting | Default | Allowed range |
| --- | --- | --- |
| `mission_max_upload_mb` | `25` | 1 to 100 MB |
| `mission_max_pdf_pages` | `200` | 1 to 2000 pages |
| `mission_max_docx_uncompressed_mb` | `50` | 1 to 500 MB uncompressed |

A value outside the range stops startup. Chat Q&A indexes each upload on the CPU while the
upload waits, so raise `mission_ingest_timeout_seconds` (default `60`) together with larger
limits.
