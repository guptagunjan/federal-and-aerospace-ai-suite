# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""MCP tool for the ground station's existing Flight Summary (POST /api/summary).

Runs in the VSS MCP image, which already has fastmcp and httpx; see docker-compose-hermes.yml.
"""

import os

import httpx
from fastmcp import FastMCP

BACKEND = os.environ.get("VIZ_BACKEND_URL", "http://viz-backend:8080")
mcp = FastMCP("uav-flight-summary")


@mcp.tool
async def uav_flight_summary(host: str, cameras: list[str], window_minutes: int = 15, max_highlights: int = 20) -> dict:
    """Summarize what one UAV's cameras described over the last `window_minutes` (1-1440).

    Built from the live scene captions (not a VSS video summary). Returns `overview`,
    `highlights_by_camera` (chronological) and `keywords`. `total_captions` 0 means no captions
    were collected: the UAV is not connected in the dashboard, the name is wrong, or the camera
    is not captioning. Get `host` and camera names from `vss_list_streams`.
    """
    body = {"host": host, "cameras": cameras, "window_minutes": window_minutes, "max_highlights": max_highlights}
    async with httpx.AsyncClient(base_url=BACKEND, timeout=65, trust_env=False) as client:
        resp = await client.post("/api/summary", json=body)
    if resp.status_code == 400:
        return {"error": resp.json().get("detail", "Invalid summary request.")}
    resp.raise_for_status()
    return resp.json()


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8000, path="/mcp", stateless_http=True)
