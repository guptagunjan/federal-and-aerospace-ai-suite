#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Checks the `make up-hermes` stack through Hermes itself: both MCP servers answer, VSS has no
# summarize tools (it cannot summarize live RTSP), and there are no tracebacks or memory growth
# over N rounds. Needs vss and uav-flight-summary registered in Hermes (hermes-skills/README.md).
#
#   ./scripts/smoke-test-hermes.sh [rounds, default 20]
set -euo pipefail

rounds=${1:-20}
containers="uav-gs-backend uav-gs-vss-nginx uav-gs-vss-mcp uav-gs-flight-summary-mcp uav-gs-vss-pipeline-manager uav-gs-vss-video-search"

fail() { echo "[smoke] FAIL: $*" >&2; exit 1; }
mem_mib() { docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $containers | awk '{split($2, a, /[A-Za-z]+/); print $1, ($2 ~ /GiB/ ? a[1] * 1024 : a[1])}'; }

for server in vss uav-flight-summary; do
  hermes mcp test "$server" >/dev/null || fail "Hermes cannot reach MCP server $server"
done
hermes mcp test uav-flight-summary | grep -q uav_flight_summary || fail "uav_flight_summary missing"
hermes mcp test vss | grep -q vss_search_video || fail "vss_search_video missing"
! hermes mcp test vss | grep -q 'vss_summarize_video\|vss_get_video_summary_timeline' \
  || fail "VSS lists summarize tools, but summarization is off for live RTSP"

before=$(mem_mib)
for _ in $(seq "$rounds"); do hermes mcp test vss >/dev/null; hermes mcp test uav-flight-summary >/dev/null; done
after=$(mem_mib)

for c in $containers; do
  ! docker logs "$c" 2>&1 | grep -qiE 'traceback|unhandled exception' || fail "$c logged an exception"
done
join <(echo "$before") <(echo "$after") | awk '{printf "[smoke] %-30s %6.0f -> %6.0f MiB\n", $1, $2, $3; if ($3 - $2 > 50) bad = 1} END {exit bad}' \
  || fail "a container grew by more than 50 MiB over $rounds rounds"
echo "[smoke] OK"
