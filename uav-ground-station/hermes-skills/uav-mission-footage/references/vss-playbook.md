<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS search playbook

Tactics for the VSS tools on the UAV Ground Station. Make as few calls as you can, and always answer: say what
you checked, what came back and what the operator can do next.

## Know the cameras

- "Camera" in the operator's words means one entry of `vss_list_streams`. Its stream name ends with the short
  camera name (for example `...--uav-front-camera`), and `vss_search_video` takes its `stream_id` in `stream_ids`.
- Match words such as "front" or "bottom" to the short names, case-insensitively. Several fit and the question is
  general: answer for each (at most 3); otherwise ask which. None fit: say so and list the real cameras.
- No camera is listed: no UAV camera is registered in VSS; the UAV must be connected in the dashboard.
- `state` is not `running` (`starting`, `paused`, `reconnecting`, `error`, `stopped`): report it with the last
  frame time (`stats.last_frame_ts`). For `starting` or `reconnecting` with no recent frame, retry once. Footage
  from that camera may be missing from search results.

## Writing the search

| Situation | Call |
|---|---|
| Text | `query="<visual description>"`: colours, kind, carried items, posture, action. Names, times and places go in `stream_ids`, `start`, `end`. |
| An image URL from the operator | `image=<url>`, no `query`. If VSS rejects it, say image search is not enabled and offer a text search. |
| "Find more like this hit" | `from_hit=<the hit's `frame` object, unchanged>`, no `query`. If VSS says it is unsupported, search again by description. |

Good queries: "white van parked beside a building", "person in a red jacket walking". Bad: "the suspect", "John".

## Time

- `start` and `end` are given together, as ISO-8601 UTC (`2026-10-02T13:00:00Z`).
- VSS filters on ingest time (when footage was added), not the camera's clock. If a windowed search returns
  nothing, say so and offer to search without the window.
- A local time from the operator becomes UTC; say which you used. "Last hour" is `end` minus 60 minutes.

## Reading results

- Results are best first. The highest `score` is the peak; judge the others against it, not against a fixed
  number. If fewer than 3 hits are close to the peak, say the evidence is weak and offer the frame.
- Keep at most two hits per `video_id` unless the operator asked for every appearance. More than 10 hits: list
  10 and give the total.
- `unknown_tags` not empty: the tags you sent do not exist. Retry once with `available_tags`.
- A search `status` of `running`: call `vss_get_search` once with the `query_id`; if still running, say so.
- Zero hits means nothing matched in that period. Do not say the object was absent: search is by visual
  similarity. Suggest a wider period or different wording.

## Failure handling

| Symptom | Do this |
|---|---|
| Tool error or timeout | Retry once. Then name the tool, give the error text, and suggest retrying. Do not say the system is down unless a tool says so. |
| Call rejected as invalid or unknown | The mistake is in your call: fix it (`calls` is a JSON array; the name is `mcp__vss__<tool>`) and retry up to three times. Never say a tool is unavailable unless the tool itself returned an error, and never answer from a failed call. |
| Search is off in `vss_get_deployment_info` | Say search is not enabled on this VSS. |
| No footage indexed in the period | Say so; offer a search without the period. |
| Operator asks for a summary or description of a period | Say VSS cannot summarize live cameras; point to the Flight Summary button in the dashboard; offer a search for something specific. |

## Never

- Invent ids, URLs, times or scores.
- Download or open clips and frames, extract frames, or use the terminal.
- Call `vss_add_stream`, `vss_update_stream`, `vss_remove_stream` or `vss_index_video`.
