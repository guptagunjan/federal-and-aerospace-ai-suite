# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-11: natural-language search through the VSS stack (against a fake VSS)."""

import asyncio
import os
import time

import httpx
import pytest

from lib import fakes, gs

gs.load()
import uav_naming  # noqa: E402
import vss_search  # noqa: E402
from fastapi import HTTPException  # noqa: E402

HOST = "10.0.0.5"
EPOCH = 1_800_000_000


@pytest.fixture(autouse=True)
def clean_naming():
    uav_naming._registry.clear()
    uav_naming._known.clear()
    yield
    uav_naming._registry.clear()
    uav_naming._known.clear()


@pytest.fixture
def vss(monkeypatch):
    server = fakes.FakeServer().start()
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(vss_search, "_client", lambda base_url=None, timeout=10.0: httpx.AsyncClient(base_url=server.url, timeout=timeout, trust_env=False))
    monkeypatch.setattr(vss_search, "_prewarm_previews", lambda results: None)
    server.hits = []
    server.add("POST", r"/search/query", lambda *_: (200, {"results": [{"query_id": "q", "results": server.hits}]}))
    server.add("GET", r"/videos", (200, {"videos": []}))
    server.add("GET", r"/streams", (200, {"streams": []}))
    yield server
    server.stop()


def hit(video_id="v1", score=0.9, peak=0.5, camera=None, host=HOST, live=True, label=None, start=0, **meta):
    stream = uav_naming.stream_name(host, camera) if camera else None
    if camera:
        uav_naming.register(stream, host, camera)
    metadata = {
        "video_id": video_id,
        "relevance_score": score,
        "segment_start": start,
        "segment_end": start + 5,
        "seek_timestamp": start + 1,
        "score_breakdown": {"max_frame_score": peak},
        "bucket_name": "video-summary",
        **({"sensor_id": stream, "is_live": True} if live and stream else {}),
        **meta,
    }
    best = {"timestamp": start + 1, "media_path": f"segments/{EPOCH}.mp4", "is_live": live}
    if label:
        best["detected_label"] = label
    metadata["best_frame_info"] = best
    return {"metadata": metadata}


def search(client, query="red car", **extra):
    return client.post("/api/search", json={"query": query, **extra})


# ── switched off ──────────────────────────────────────────────────────────────


def test_search_is_off_unless_enabled(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/status").json() == {"enabled": False, "reachable": False, "search_enabled": False}
    assert search(client).status_code == 404
    assert client.get("/api/search/sources").status_code == 404
    assert client.get("/api/search-video", params={"path": "bucket/x.mp4"}).status_code == 404
    assert client.get("/api/search-frame", params={"video_id": "v", "timestamp": 1}).status_code == 404


# ── status ────────────────────────────────────────────────────────────────────


def test_status_reports_reachability_and_the_search_feature(client, vss):
    vss.add("GET", r"/health", (200, {}), first=True)
    vss.add("GET", r"/app/features", (200, {"search": "FEATURE_ON"}))
    data = client.get("/api/search/status").json()
    assert data["enabled"] and data["reachable"] and data["search_enabled"]
    assert {"preview_available", "default", "preview_height"} <= set(data["playback"])


def test_status_when_search_is_not_a_feature_of_vss(client, vss):
    vss.add("GET", r"/health", (200, {}), first=True)
    vss.add("GET", r"/app/features", (200, {"search": "FEATURE_OFF"}))
    assert client.get("/api/search/status").json()["search_enabled"] is False


def test_status_when_vss_is_down(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(
        vss_search, "_client", lambda base_url=None, timeout=10.0: httpx.AsyncClient(base_url="http://127.0.0.1:9", timeout=timeout, trust_env=False)
    )
    data = client.get("/api/search/status").json()
    assert data["reachable"] is False and data["error"] == "VSS is not reachable"


def test_sources_lists_every_uav_with_its_cameras(client, vss):
    uav_naming.register(uav_naming.stream_name("10.0.0.6", "rear"), "10.0.0.6", "rear")
    uav_naming.register(uav_naming.stream_name(HOST, "front"), HOST, "front")
    uav_naming.register(uav_naming.stream_name(HOST, "back"), HOST, "back")
    assert client.get("/api/search/sources").json() == {
        "hosts": [{"host": "10.0.0.5", "cameras": ["back", "front"]}, {"host": "10.0.0.6", "cameras": ["rear"]}]
    }


# ── request validation ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": ""},
        {"query": "x" * 501},
        {"query": "a", "timeFilter": {"value": 0, "unit": "hours"}},
        {"query": "a", "timeFilter": {"value": 1, "unit": "years"}},
        {"query": "a", "timeFilter": {"value": 10001, "unit": "days"}},
        {"query": "a", "host": "a b"},
        {"query": "a", "host": ""},
        {"query": "a", "tags": "x" * 501},
    ],
)
def test_search_rejects_bad_requests(client, vss, body):
    assert client.post("/api/search", json=body).status_code == 422


def test_a_blank_query_is_a_400(client, vss):
    assert search(client, "   ").status_code == 400


@pytest.mark.parametrize("unit", ["minutes", "hours", "days", "weeks"])
def test_time_filters_are_passed_on(client, vss, unit):
    search(client, "car", timeFilter={"value": 3, "unit": unit})
    assert vss.requests[0][3]["timeFilter"] == {"value": 3, "unit": unit}


# ── results ───────────────────────────────────────────────────────────────────


def test_a_live_hit_is_described_with_its_uav_camera_time_and_urls(client, vss):
    vss.hits = [hit(camera="front", label="car")]
    body = search(client, "car").json()
    result = body["results"][0]
    assert result["source"] == "live" and (result["camera"], result["host"]) == ("front", HOST)
    assert result["captured_at"].startswith("2027-01-15T08:") and result["detected_label"] == "car"
    assert result["thumbnail_url"].startswith("/api/search-frame?video_id=v1") and "timestamp=1.0" in result["thumbnail_url"]
    assert result["video_proxy_url"] == "/api/search-video?path=video-summary/v1/source.mp4"
    assert body["query"] == "car" and body["total_matches"] == 1 and body["filtered_out"] == 0


def test_an_uploaded_video_has_no_uav(client, vss):
    vss.hits = [hit(video_id="u1", camera=None, live=False)]
    vss.add(
        "GET",
        r"/videos",
        (200, {"videos": [{"videoId": "u1", "name": "clip.mp4", "dataStore": {"fileName": "clip.mp4", "bucket": "b"}, "url": "u1/clip.mp4"}]}),
        first=True,
    )
    result = search(client).json()["results"][0]
    assert result["source"] == "upload" and result["camera"] is None and result["host"] is None and result["filename"] == "clip.mp4"


def test_hits_without_metadata_are_skipped(client, vss):
    vss.hits = [{"nometa": 1}, {"metadata": "x"}, hit(camera="front")]
    assert len(search(client).json()["results"]) == 1


def test_the_same_segment_returned_by_two_queries_appears_once(client, vss):
    uav_naming.note_known(HOST, ["a"])
    uav_naming.note_known("10.0.0.6", ["a"])
    vss.hits = [hit(camera="a")]  # every scoped query returns the same segment
    assert len(search(client).json()["results"]) == 1
    assert len(vss.requests) >= 3 and all(r[0] in ("POST", "GET") for r in vss.requests)


def test_each_uav_and_camera_is_asked_for_its_own_best_matches(client, vss):
    uav_naming.register(uav_naming.stream_name(HOST, "front"), HOST, "front")
    uav_naming.register(uav_naming.stream_name("10.0.0.6", "front"), "10.0.0.6", "front")
    search(client)
    tags = [body.get("tags") for method, path, _q, body in vss.requests if method == "POST"]
    assert None in tags and HOST in tags and "10.0.0.6" in tags
    assert uav_naming.stream_name(HOST, "front") in tags and uav_naming.stream_name("10.0.0.6", "front") in tags


def test_an_explicit_tag_is_the_only_scope(client, vss):
    search(client, tags="special")
    assert [body.get("tags") for method, _p, _q, body in vss.requests if method == "POST"] == ["special"]


def test_scoping_to_a_uav_keeps_its_clips_and_uploads_only(client, vss):
    vss.hits = [hit("m", camera="front", host=HOST), hit("o", camera="front", host="10.0.0.6", start=10), hit("u", camera=None, live=False, start=20)]
    ids = {r["video_id"] for r in search(client, host=HOST).json()["results"]}
    assert ids == {"m", "u"}


def test_scoping_to_a_camera(client, vss):
    vss.hits = [hit("f", camera="front"), hit("b", camera="back", start=10)]
    assert {r["video_id"] for r in search(client, camera="front").json()["results"]} == {"f"}


def test_weak_matches_are_filtered_by_peak_score(client, vss, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.3)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_RELATIVE_CUTOFF", 0.0)
    vss.hits = [hit("strong", peak=0.5, camera="front"), hit("weak", peak=0.1, camera="front", start=10)]
    body = search(client).json()
    assert [r["video_id"] for r in body["results"]] == ["strong"] and body["filtered_out"] == 1 and body["total_matches"] == 2


def test_matches_far_below_the_best_of_the_same_camera_are_dropped(client, vss, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.0)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_RELATIVE_CUTOFF", 0.9)
    vss.hits = [
        hit("best", peak=0.5, camera="front"),
        hit("near", peak=0.46, camera="front", start=10),
        hit("far", peak=0.3, camera="front", start=20),
        hit("other-cam", peak=0.31, camera="back", start=30),
    ]
    ids = {r["video_id"] for r in search(client).json()["results"]}
    assert ids == {"best", "near", "other-cam"}, "the cut-off is per camera, so a weaker camera is still shown"


def test_hits_without_a_peak_score_are_kept(client, vss):
    entry = hit("old", camera="front")
    del entry["metadata"]["score_breakdown"]
    vss.hits = [entry]
    assert len(search(client).json()["results"]) == 1


@pytest.mark.parametrize("mode,kept", [("crops", {"car", "nolabel"}), ("strict", {"car"}), ("off", {"car", "nolabel", "tree"})])
def test_object_words_in_the_query_filter_by_detected_label(client, vss, monkeypatch, mode, kept):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", mode)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.0)
    vss.hits = [hit("car", camera="front", label="car"), hit("tree", camera="front", label="tree", start=10), hit("nolabel", camera="front", start=20)]
    assert {r["video_id"] for r in search(client, "a red car").json()["results"]} == kept


def test_one_busy_camera_cannot_crowd_out_the_others(client, vss, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_MAX_RESULTS", 2)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.0)
    vss.hits = [hit(f"f{i}", score=0.9 - i / 100, camera="front", start=i * 10) for i in range(5)] + [hit("b0", score=0.1, camera="back", start=99)]
    results = search(client).json()["results"]
    assert [r["video_id"] for r in results[:2]] == ["f0", "b0"], "results alternate between cameras"
    assert sum(1 for r in results if r["camera"] == "front") == 2, "at most VSS_MAX_RESULTS per camera"


# ── failures ──────────────────────────────────────────────────────────────────


def test_vss_rejecting_the_query_is_a_400_with_its_message(client, vss):
    vss.add("POST", r"/search/query", (400, {"message": ["query too vague", "try again"]}), first=True)
    response = search(client)
    assert response.status_code == 400 and "query too vague; try again" in response.json()["detail"]


def test_a_vss_server_error_is_a_502(client, vss):
    vss.add("POST", r"/search/query", (500, {"detail": "boom"}), first=True)
    response = search(client)
    assert response.status_code == 502 and "boom" in response.json()["detail"]


def test_vss_being_down_is_a_502(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(
        vss_search, "_client", lambda base_url=None, timeout=10.0: httpx.AsyncClient(base_url="http://127.0.0.1:9", timeout=timeout, trust_env=False)
    )
    response = search(client)
    assert response.status_code == 502 and "Cannot reach the VSS search service" in response.json()["detail"]


def test_one_failing_scope_does_not_lose_the_others(client, vss):
    uav_naming.register(uav_naming.stream_name(HOST, "front"), HOST, "front")
    uav_naming.register(uav_naming.stream_name("10.0.0.6", "front"), "10.0.0.6", "front")
    calls = []

    def flaky(path, query, body):
        calls.append(body.get("tags"))
        return (500, {"detail": "x"}) if body.get("tags") == "10.0.0.6" else (200, {"results": [{"results": [hit(camera="front")]}]})

    vss.add("POST", r"/search/query", flaky, first=True)
    assert len(search(client).json()["results"]) == 1 and "10.0.0.6" in calls


# ── object paths and media ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,ok",
    [
        ("bucket/a/source.mp4", True),
        ("b/segments/1.mp4", True),
        ("a/../b", False),
        ("a//b", False),
        ("a/./b", False),
        ("a/b c", False),
        ("a/b;c", False),
        ("a/%2e%2e/b", False),
        ("", False),
    ],
)
def test_object_path_safety(path, ok):
    assert vss_search._is_safe_object_path(path) is ok


@pytest.mark.parametrize(
    "value,expected",
    [
        ("/video-summary/v1/source.mp4", "video-summary/v1/source.mp4"),
        ("video-summary/v1", None),
        ("/b/v/download", None),
        ("/b/v?x=1", None),
        (None, None),
        (3, None),
        ("/a/../b", None),
    ],
)
def test_object_path_from_url(value, expected):
    assert vss_search._object_path_from_url(value) == expected


def test_object_path_resolution_order():
    assert vss_search._resolve_object_path({"video_rel_url": "/b/rel.mp4", "video_url": "/b/url.mp4"}, None) == "b/rel.mp4"
    assert vss_search._resolve_object_path({"video_url": "/b/url.mp4"}, None) == "b/url.mp4"
    assert vss_search._resolve_object_path({}, {"dataStore": {"bucket": "bk"}, "url": "x/y.mp4"}) == "bk/x/y.mp4"
    assert vss_search._resolve_object_path({"video_id": "v9", "bucket_name": "bk"}, None) == "bk/v9/source.mp4"
    assert vss_search._resolve_object_path({"video_id": "../v"}, None) is None
    assert vss_search._resolve_object_path({}, None) is None


def test_frame_parameters_prefer_the_best_frame_and_reject_unsafe_ids():
    params = vss_search._frame_params({"video_id": "v", "best_frame_info": {"timestamp": 12.3456, "media_path": "segments/1.mp4"}, "bucket_name": "b"})
    assert params == {"video_id": "v", "timestamp": 12.346, "bucket_name": "b", "media_path": "segments/1.mp4"}
    assert vss_search._frame_params({"video_id": "../x", "seek_timestamp": 1}) is None
    assert vss_search._frame_params({"video_id": "v"}) is None
    assert vss_search._frame_params({"video_id": "v", "seek_timestamp": -5})["timestamp"] == 0.0
    assert "media_path" not in vss_search._frame_params({"video_id": "v", "seek_timestamp": 1, "media_path": "../etc/passwd"})


def test_live_segments_are_named_after_their_start_time():
    assert vss_search._live_captured_at(f"segments/{EPOCH}.mp4", 5) == "2027-01-15T08:00:05+00:00"
    assert vss_search._live_captured_at("segments/abc.mp4", 0) is None and vss_search._live_captured_at(None, 0) is None


def test_tags_may_arrive_as_a_list_or_a_comma_separated_string():
    assert vss_search._as_tag_list(["uav", " a ", ""]) == ["uav", "a"]
    assert vss_search._as_tag_list("uav, a,,b") == ["uav", "a", "b"]
    assert vss_search._as_tag_list(None) == [] and vss_search._as_tag_list(5) == []


def test_attribution_prefers_the_sensor_id_then_the_tags():
    name = uav_naming.stream_name(HOST, "front")
    uav_naming.register(name, HOST, "front")
    assert vss_search._attribute_result({"sensor_id": name}, None) == ("front", HOST)
    assert vss_search._attribute_result({"tags": ["uav", "10.0.0.9", "rear"]}, None) == ("rear", "10.0.0.9")
    assert vss_search._attribute_result({}, {"stream_name": "uav-legacy-cam"}) == ("uav-legacy-cam", None)
    assert vss_search._attribute_result({}, None) == (None, None)


def test_the_search_video_route_checks_the_path(client, vss):
    for path in ("../etc/passwd", "bucket", "a/../b", "a b/c"):
        assert client.get("/api/search-video", params={"path": path}).status_code in (400, 422), path


def test_the_search_video_route_streams_from_the_object_store(client, vss, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_DATASTORE_URL", vss.url)
    monkeypatch.setattr(vss_search, "_client", lambda base_url=None, timeout=10.0: httpx.AsyncClient(base_url=vss.url, timeout=timeout, trust_env=False))
    vss.add("GET", r"/video-summary/v1/source\.mp4", (200, b"\x00\x00\x00\x18ftypmp42"))
    response = client.get("/api/search-video", params={"path": "video-summary/v1/source.mp4"})
    assert response.status_code == 200 and response.headers["content-type"] == "video/mp4" and response.content.startswith(b"\x00\x00")
    vss.add("GET", r"/video-summary/missing\.mp4", (404, b""), first=True)
    assert client.get("/api/search-video", params={"path": "video-summary/missing.mp4"}).status_code == 404


def test_the_search_frame_route_validates_its_input(client, vss):
    for params in (
        {"video_id": "../x", "timestamp": 1},
        {"video_id": "v", "timestamp": -1},
        {"video_id": "v", "timestamp": 1, "width": 10},
        {"video_id": "v", "timestamp": 1, "media_path": "../x"},
    ):
        assert client.get("/api/search-frame", params=params).status_code in (400, 422), params


def test_a_frame_is_fetched_once_and_then_served_from_the_cache(client, vss):
    calls = []
    vss.add("GET", r"/frames", lambda p, q, b: calls.append(q) or (200, b"\xff\xd8jpeg", "image/jpeg"), first=True)
    vss_search._thumbnail_cache.clear()
    params = {"video_id": "cache-me", "timestamp": 1.5}
    first, second = client.get("/api/search-frame", params=params), client.get("/api/search-frame", params=params)
    assert first.status_code == second.status_code == 200
    assert len(calls) == 1, "the second request must come from the cache"


# ── which object words in a query pick a label ─────────────────────────────────


@pytest.mark.parametrize(
    "query,labels",
    [
        ("a red car on the road", {"car"}),
        ("Pickup truck near the SUV", {"car", "truck"}),
        ("people and a bus", {"person", "bus"}),
        ("vehicles", {"car", "truck", "bus", "motorcycle"}),
        ("a boat, an aircraft; bike-lane", {"boat", "airplane", "bicycle"}),
        ("sunny day over the field", set()),
        ("", set()),
        # a word that only contains an object word is not that object
        ("business center", set()),
        ("scarf", set()),
        ("caravan", set()),
        ("carpet and busy street", set()),
        ("manhole", set()),
    ],
)
def test_only_whole_words_of_the_query_pick_an_object_label(query, labels):
    assert vss_search._query_labels(query) == labels


@pytest.mark.parametrize(
    "mode,kept",
    [("crops", ["car", None, "other-less"]), ("strict", ["car"]), ("off", ["car", "truck", None, "other-less"])],
)
def test_a_wrong_class_crop_is_dropped_but_a_hit_without_a_crop_depends_on_the_mode(monkeypatch, mode, kept):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", mode)
    hits = [{"detected_label": "car"}, {"detected_label": "truck"}, {}, {"detected_label": "", "id": "other-less"}]
    result = vss_search._filter_by_label(hits, {"car"})
    names = [r.get("detected_label") or ("other-less" if r.get("id") else None) for r in result]
    assert names == kept


def test_without_a_label_in_the_query_nothing_is_filtered(monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", "strict")
    hits = [{"detected_label": "truck"}, {}]
    assert vss_search._filter_by_label(hits, set()) == hits


def run(coro):
    return asyncio.run(coro)


class Proc:
    def __init__(self, returncode=0, out=b"data", err=b"", delay=0.0):
        self.returncode, self.out, self.err, self.delay, self.killed, self.stdin_seen = returncode, out, err, delay, False, None

    async def communicate(self, stdin_data=None):
        self.stdin_seen = stdin_data
        await asyncio.sleep(self.delay)
        return self.out, self.err

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.fixture
def ffmpeg(monkeypatch):
    calls = []
    holder = {"proc": Proc()}

    async def create(*args, **kwargs):
        calls.append((args, kwargs))
        return holder["proc"]

    monkeypatch.setattr(vss_search, "FFMPEG", "/usr/bin/ffmpeg")
    monkeypatch.setattr(vss_search.asyncio, "create_subprocess_exec", create)
    return calls, holder


# ── ffmpeg ─────────────────────────────────────────────────────────────────────


def test_ffmpeg_gets_an_argument_list_never_a_shell_and_returns_stdout(ffmpeg):
    calls, holder = ffmpeg
    assert run(vss_search._run_ffmpeg(["-i", "x; rm -rf /"], stdin_data=b"in")) == b"data"
    args, _ = calls[0]
    assert args[0] == "/usr/bin/ffmpeg" and args[-2:] == ("-i", "x; rm -rf /") and holder["proc"].stdin_seen == b"in"


def test_ffmpeg_without_input_reads_no_stdin(ffmpeg):
    calls, _ = ffmpeg
    run(vss_search._run_ffmpeg(["-version"]))
    assert calls[0][1]["stdin"] == asyncio.subprocess.DEVNULL


def test_a_failing_ffmpeg_reports_its_last_words(ffmpeg):
    _, holder = ffmpeg
    holder["proc"] = Proc(returncode=1, err=b"x" * 500 + b"moov atom not found")
    with pytest.raises(RuntimeError, match="exited 1: .*moov atom not found") as caught:
        run(vss_search._run_ffmpeg([]))
    assert len(str(caught.value)) < 400


def test_a_slow_ffmpeg_is_killed(ffmpeg):
    _, holder = ffmpeg
    holder["proc"] = Proc(delay=5)
    with pytest.raises(RuntimeError, match="timed out"):
        run(vss_search._run_ffmpeg([], timeout=0.01))
    assert holder["proc"].killed


# ── downloading from the object store ──────────────────────────────────────────


def _store(monkeypatch, handler):
    monkeypatch.setattr(vss_search, "_client", lambda *a, **k: httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://store"))


def test_an_object_is_written_to_the_destination(monkeypatch, tmp_path):
    _store(monkeypatch, lambda request: httpx.Response(200, content=b"video-bytes"))
    run(vss_search._download_object("bucket/a.mp4", tmp_path / "out"))
    assert (tmp_path / "out").read_bytes() == b"video-bytes"


@pytest.mark.parametrize("status", [403, 404])
def test_a_missing_or_forbidden_object_is_media_not_found(monkeypatch, tmp_path, status):
    _store(monkeypatch, lambda request: httpx.Response(status))
    with pytest.raises(vss_search._MediaNotFound):
        run(vss_search._download_object("bucket/a.mp4", tmp_path / "out"))


def test_another_store_error_is_a_runtime_error(monkeypatch, tmp_path):
    _store(monkeypatch, lambda request: httpx.Response(500))
    with pytest.raises(RuntimeError, match="HTTP 500"):
        run(vss_search._download_object("bucket/a.mp4", tmp_path / "out"))


def test_a_source_video_over_the_limit_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "PREVIEW_SOURCE_MAX_BYTES", 5)
    _store(monkeypatch, lambda request: httpx.Response(200, content=b"0123456789"))
    with pytest.raises(RuntimeError, match="too large"):
        run(vss_search._download_object("bucket/a.mp4", tmp_path / "out"))


# ── the preview cache ──────────────────────────────────────────────────────────


@pytest.fixture
def previews(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path / "previews")
    steps = []

    async def download(path, dest):
        steps.append(("download", path))
        dest.write_bytes(b"source")

    async def transcode(args, stdin_data=None, timeout=60.0):
        steps.append(("ffmpeg", args[-1]))
        open(args[-1], "wb").write(b"preview")
        return b""

    monkeypatch.setattr(vss_search, "_download_object", download)
    monkeypatch.setattr(vss_search, "_run_ffmpeg", transcode)
    return steps


def test_a_preview_is_made_once_and_then_served_from_the_cache(previews):
    first = run(vss_search._ensure_preview("bucket/a.mp4"))
    second = run(vss_search._ensure_preview("bucket/a.mp4"))
    assert first == second and first.read_bytes() == b"preview"
    assert [s[0] for s in previews] == ["download", "ffmpeg"]
    assert oct(first.parent.stat().st_mode & 0o777) == "0o700"


def test_two_requests_for_one_video_transcode_it_once(previews):
    async def both():
        return await asyncio.gather(vss_search._ensure_preview("bucket/b.mp4"), vss_search._ensure_preview("bucket/b.mp4"))

    one, two = run(both())
    assert one == two and [s[0] for s in previews].count("ffmpeg") == 1


def test_a_failed_download_leaves_no_preview_and_frees_the_lock(monkeypatch, previews):
    async def broken(path, dest):
        raise vss_search._MediaNotFound(path)

    monkeypatch.setattr(vss_search, "_download_object", broken)
    with pytest.raises(vss_search._MediaNotFound):
        run(vss_search._ensure_preview("bucket/c.mp4"))
    assert not list(vss_search.VSS_PREVIEW_CACHE_DIR.glob("*.mp4")) and not vss_search._preview_locks


def test_the_oldest_previews_go_first_when_the_cache_is_over_its_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_MB", 1)
    now = time.time()
    for age, name in enumerate(["old", "middle", "new"]):
        f = tmp_path / f"{name}.mp4"
        f.write_bytes(b"0" * 600_000)
        os.utime(f, (now - (10 - age), now - (10 - age)))
    vss_search._prune_preview_cache()
    assert sorted(p.name for p in tmp_path.glob("*.mp4")) == ["new.mp4"]


def test_a_cache_folder_that_cannot_be_read_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path / "missing")
    vss_search._prune_preview_cache()


def test_previews_need_ffmpeg_and_the_setting(monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_ENABLED", True)
    monkeypatch.setattr(vss_search, "FFMPEG", None)
    assert vss_search._previews_available() is False
    monkeypatch.setattr(vss_search, "FFMPEG", "/usr/bin/ffmpeg")
    assert vss_search._previews_available() is True


def test_the_first_videos_of_a_result_list_are_prepared_ahead(monkeypatch):
    warmed = []

    async def ensure(path):
        warmed.append(path)
        if path.endswith("bad.mp4"):
            raise RuntimeError("boom")

    monkeypatch.setattr(vss_search, "_previews_available", lambda: True)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_PREWARM", 2)
    monkeypatch.setattr(vss_search, "_ensure_preview", ensure)
    results = [{"video_proxy_url": f"/api/search-video?path={p}"} for p in ("b%2Fa.mp4", "b%2Fa.mp4", "b%2Fbad.mp4", "b%2Fthird.mp4")] + [{}]

    async def go():
        vss_search._prewarm_previews(results)
        await asyncio.sleep(0.05)

    run(go())
    assert warmed == ["b/a.mp4", "b/bad.mp4"], "two distinct videos, the repeat counted once"


@pytest.mark.parametrize("available,prewarm", [(False, 2), (True, 0)])
def test_nothing_is_prepared_when_previews_or_prewarming_are_off(monkeypatch, available, prewarm):
    monkeypatch.setattr(vss_search, "_previews_available", lambda: available)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_PREWARM", prewarm)
    vss_search._prewarm_previews([{"video_proxy_url": "/api/search-video?path=a"}])


# ── thumbnails ─────────────────────────────────────────────────────────────────


@pytest.fixture
def frames(monkeypatch):
    vss_search._thumbnail_cache.clear()
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(vss_search, "FFMPEG", "/usr/bin/ffmpeg")
    seen = []
    reply = {"response": httpx.Response(200, content=b"png", headers={"content-type": "image/png"})}

    def handler(request):
        seen.append(dict(request.url.params))
        return reply["response"]

    monkeypatch.setattr(vss_search, "_client", lambda *a, **k: httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://vss"))
    yield seen, reply
    vss_search._thumbnail_cache.clear()


def frame(**kw):
    return run(vss_search.search_frame(**{"video_id": "v1", "timestamp": 3.0, "bucket_name": None, "media_path": None, "width": None, **kw}))


def test_a_resized_thumbnail_is_a_jpeg_and_is_cached(monkeypatch, frames):
    seen, _ = frames

    async def resize(args, stdin_data=None, timeout=60.0):
        assert any("scale='min(320,iw)'" in a for a in args)
        return b"jpeg"

    monkeypatch.setattr(vss_search, "_run_ffmpeg", resize)
    first = frame(width=320)
    assert first.body == b"jpeg" and first.media_type == "image/jpeg"
    assert frame(width=320).body == b"jpeg" and len(seen) == 1, "the second request came from the cache"


def test_a_failed_resize_serves_the_full_size_frame(monkeypatch, frames):
    async def broken(*a, **k):
        raise RuntimeError("ffmpeg exited 1")

    monkeypatch.setattr(vss_search, "_run_ffmpeg", broken)
    result = frame(width=320)
    assert result.body == b"png" and result.media_type == "image/png"
    assert not vss_search._thumbnail_cache, "only JPEGs are cached"


def test_the_thumbnail_cache_is_bounded(monkeypatch, frames):
    monkeypatch.setattr(vss_search, "THUMBNAIL_CACHE_ENTRIES", 2)
    _, reply = frames
    reply["response"] = httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"})
    for t in (1.0, 2.0, 3.0):
        frame(timestamp=t)
    assert len(vss_search._thumbnail_cache) == 2


@pytest.mark.parametrize("status,expected", [(404, 404), (400, 404), (500, 502)])
def test_a_missing_frame_is_a_404_and_a_server_error_a_502(frames, status, expected):
    _, reply = frames
    reply["response"] = httpx.Response(status)
    with pytest.raises(HTTPException) as caught:
        frame()
    assert caught.value.status_code == expected


def test_a_reply_that_is_not_an_image_is_not_available(frames):
    _, reply = frames
    reply["response"] = httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
    with pytest.raises(HTTPException) as caught:
        frame()
    assert caught.value.status_code == 502, "VSS answered, but not with a picture: a gateway problem, not a missing frame"


def test_the_frame_request_passes_the_bucket_and_a_safe_media_path_on(frames):
    seen, _ = frames
    frame(bucket_name="b", media_path="a/b.mp4")
    assert seen[0]["bucket_name"] == "b" and seen[0]["media_path"] == "a/b.mp4"


def test_a_media_path_that_climbs_out_of_the_store_is_refused(frames):
    with pytest.raises(HTTPException) as caught:
        frame(media_path="../../etc/passwd")
    assert caught.value.status_code == 400
