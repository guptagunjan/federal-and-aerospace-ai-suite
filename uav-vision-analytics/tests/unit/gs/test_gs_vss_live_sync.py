# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-12: which live feeds the ground station asks VSS to index, pause, resume or recreate."""

import asyncio
import contextlib

import httpx
import pytest

from lib import gs

gs.load()
import uav_naming  # noqa: E402
import vss_live_sync as sync  # noqa: E402
import vss_search  # noqa: E402

HOST = "10.0.0.5"
NOW = 10_000.0


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    uav_naming._registry.clear()
    uav_naming._known.clear()
    sync._hosts.clear()
    sync._recreated_at.clear()
    sync._last_running.clear()
    monkeypatch.setattr(sync, "_rtsp_port", 8555)
    sync._hosts[HOST] = sync._new_host_state()
    yield
    uav_naming._registry.clear()
    sync._hosts.clear()


def detected(*cameras, reachable=True):
    return {"reachable": reachable, "cameras": [{"camera": c} for c in cameras]}


def stream(camera, state="running", host=HOST, url=None, name=None):
    name = name or uav_naming.stream_name(host, camera)
    return {"stream_name": name, "state": state, "stream_url": url or f"rtsp://{host}:8555/{camera}", "stream_id": f"id-{camera}"}


def plan(cams, streams=(), now=NOW, reachable=True):
    return sync._plan_host(HOST, detected(*cams, reachable=reachable), list(streams), now)


def actions(result):
    return sorted((kind, name) for kind, name, _camera, _stream in result["start"])


def test_a_new_camera_is_registered_as_a_host_qualified_stream_pulling_the_remote_rtsp_url():
    result = plan(["uav-front-camera"])
    name = uav_naming.stream_name(HOST, "uav-front-camera")
    assert result["start"] == [("register", name, "uav-front-camera", None)] and result["wanted"] == {name: "uav-front-camera"}
    assert result["delete"] == [] and result["pause"] == [] and result["error"] is None


def test_the_registry_is_updated_before_anything_is_sent(monkeypatch):
    plan(["a", "b"])
    assert uav_naming.info_for(uav_naming.stream_name(HOST, "a")) == (HOST, "a")
    assert uav_naming.stream_names_for_host(HOST) == {uav_naming.stream_name(HOST, c) for c in ("a", "b")}


def test_a_running_feed_needs_nothing():
    result = plan(["a"], [stream("a")])
    assert result["start"] == [] and result["delete"] == [] and result["pause"] == []


def test_a_paused_feed_is_resumed():
    paused = stream("a", "paused")
    assert plan(["a"], [paused])["start"] == [("resume", paused["stream_name"], "a", paused)]


def test_a_feed_that_moved_to_another_url_is_deleted_and_registered_again():
    old = stream("a", url="rtsp://10.0.0.5:9999/a")
    result = plan(["a"], [old])
    assert result["delete"] == [old] and actions(result) == [("register", old["stream_name"])]


@pytest.mark.parametrize("state", ["error", "stopped"])
def test_a_failed_feed_is_recreated_but_not_on_every_pass(state):
    failed = stream("a", state)
    first = plan(["a"], [failed])
    assert first["delete"] == [failed] and len(first["start"]) == 1
    sync._recreated_at[failed["stream_name"]] = NOW - 10
    assert plan(["a"], [failed], now=NOW)["start"] == [], "inside the back-off an unreachable source must not be recreated"
    sync._recreated_at[failed["stream_name"]] = NOW - sync.RECREATE_BACKOFF_SECONDS - 1
    assert len(plan(["a"], [failed], now=NOW)["start"]) == 1


@pytest.mark.parametrize("state", list(sync.ACTIVE_STATES))
def test_a_feed_of_a_camera_that_stopped_is_paused_so_it_frees_its_slot(state):
    gone = stream("gone", state)
    assert plan(["a"], [gone, stream("a")])["pause"] == [gone]


@pytest.mark.parametrize("state", list(sync.IDLE_STATES))
def test_a_stopped_camera_whose_feed_is_already_idle_is_left_alone(state):
    assert plan(["a"], [stream("gone", state), stream("a")])["pause"] == []


def test_streams_of_other_hosts_and_foreign_streams_are_never_touched():
    other_host = stream("a", host="10.0.0.6")
    foreign = {"stream_name": "someone-elses-stream", "state": "running", "stream_url": "rtsp://x/y"}
    result = plan([], [other_host, foreign])
    assert result["pause"] == [] and result["delete"] == [] and result["owned"] == {}


def test_a_legacy_stream_is_adopted_by_the_first_host_that_sees_it():
    legacy = {"stream_name": "uav-front-camera", "state": "running", "stream_url": "rtsp://x/y"}
    result = plan([], [legacy])
    assert "uav-front-camera" in result["owned"] and uav_naming.info_for("uav-front-camera") == (HOST, "uav-front-camera")
    assert result["pause"] == [legacy], "its camera is not detected any more, so it is paused"
    sync._hosts["10.0.0.6"] = sync._new_host_state()
    assert sync._plan_host("10.0.0.6", detected(), [legacy], NOW)["owned"] == {}, "a second host must not also claim it"


def test_an_unreachable_host_keeps_its_feeds_for_a_while_then_pauses_them():
    running = stream("a")
    first = plan([], [running], reachable=False)
    assert first["pause"] == [] and "not reachable" in first["error"]
    later = plan([], [running], now=NOW + sync.UNREACHABLE_PAUSE_SECONDS + 1, reachable=False)
    assert later["pause"] == [running]


def test_an_unreachable_host_does_not_pause_feeds_that_are_already_idle():
    idle = stream("a", "paused")
    plan([], [idle], reachable=False)
    assert plan([], [idle], now=NOW + 999, reachable=False)["pause"] == []


def test_coming_back_resets_the_unreachable_timer():
    plan([], [], reachable=False)
    assert sync._hosts[HOST]["unreachable_since"] == NOW
    plan(["a"])
    assert sync._hosts[HOST]["unreachable_since"] is None


def test_detected_cameras_are_deduplicated_and_sorted():
    result = sync._plan_host(HOST, {"reachable": True, "cameras": [{"camera": "b"}, {"camera": "a"}, {"camera": "b"}, {"nocamera": 1}, "junk"]}, [], NOW)
    assert list(result["wanted"].values()) == ["a", "b"]


# ── how a feed is shown ───────────────────────────────────────────────────────


def test_a_starting_feed_that_ran_a_moment_ago_is_still_shown_as_running():
    """VSS re-opens a live stream every few segments and reports 'starting' for that moment."""
    name = uav_naming.stream_name(HOST, "a")
    uav_naming.register(name, HOST, "a")
    assert sync._summary({"stream_name": name, "state": "running"}, HOST)["state"] == "running"
    assert sync._summary({"stream_name": name, "state": "starting"}, HOST)["state"] == "running"
    sync._last_running[name] -= sync.RESTART_GRACE_SECONDS + 1
    assert sync._summary({"stream_name": name, "state": "starting"}, HOST)["state"] == "starting"


def test_a_feed_never_seen_running_is_starting_unless_it_already_has_embeddings():
    assert sync._summary({"stream_name": "uav-x--c", "state": "starting"}, HOST)["state"] == "starting"
    assert sync._summary({"stream_name": "uav-y--c", "state": "starting", "stats": {"embeddings_created": 5}}, HOST)["state"] == "running"


def test_the_summary_names_the_camera_and_counts_embeddings():
    name = uav_naming.stream_name(HOST, "uav-front-camera")
    summary = sync._summary({"stream_name": name, "state": "running", "stream_id": "i", "stats": {"embeddings_created": 7}}, HOST)
    assert summary["camera"] == "uav-front-camera" and summary["embeddings_created"] == 7 and summary["stream_id"] == "i"


# ── HTTP ──────────────────────────────────────────────────────────────────────


def test_live_sync_is_off_unless_search_is_enabled(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/live-sync").status_code == 404
    assert client.post("/api/search/live-sync", json={"host": HOST}).status_code == 404
    assert client.request("DELETE", "/api/search/live-sync", json={"host": HOST}).status_code == 404


@pytest.mark.parametrize("host", ["a b", "a/b", "", "a;b", "x" * 254])
def test_live_sync_rejects_bad_hosts(client, monkeypatch, host):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    assert client.post("/api/search/live-sync", json={"host": host}).status_code == 422


def test_status_describes_capacity_and_tracked_hosts(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    data = client.get("/api/search/live-sync").json()
    assert data["enabled"] is True and data["capacity"]["limit"] == sync.LIVE_STREAM_MAX and HOST in data["hosts"]
    assert data["interval_seconds"] == sync.SYNC_INTERVAL_SECONDS


def test_the_stream_limit_equals_the_dataprep_limit_in_compose():
    """VSS dataprep refuses more live streams than MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT (HTTP 503)."""
    from lib import repo

    compose = (repo.GS / "docker-compose-vss.yml").read_text(encoding="utf-8")
    env = repo.env_keys(repo.GS / ".env.example")
    assert "MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT: ${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in compose
    assert "VSS_LIVE_STREAM_MAX_CONCURRENT=${VSS_LIVE_STREAM_MAX_CONCURRENT:-8}" in (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    assert env["VSS_LIVE_STREAM_MAX_CONCURRENT"] == "8" == str(sync.LIVE_STREAM_MAX)


class FakeVss:
    """The few stream calls of VSS: list, register, patch state, delete."""

    def __init__(self, streams=None):
        self.streams = list(streams or [])
        self.calls = []
        self.fail = {}  # (method) -> exception to raise
        self.limit = None  # registering beyond this many answers "Maximum of N"

    async def __call__(self, client, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("json")))
        if method in self.fail:
            raise self.fail[method]
        if method == "GET":
            return {"streams": [dict(s) for s in self.streams]}
        if method == "POST":
            if self.limit is not None and len(self.streams) >= self.limit:
                raise RuntimeError("POST /streams -> 400: Maximum of 1 live streams")
            body = kwargs["json"]
            self.streams.append(
                {
                    "stream_id": f"id{len(self.streams)}",
                    "stream_name": body["stream_name"],
                    "stream_url": body["stream_url"],
                    "state": "running",
                    "tags": body["tags"],
                }
            )
            return {}
        stream_id = url.rsplit("/", 1)[1]
        target = next(s for s in self.streams if s["stream_id"] == stream_id)
        if method == "PATCH":
            target["state"] = kwargs["json"]["state"]
        else:
            self.streams.remove(target)
        return {}

    def verbs(self, method):
        return [c for c in self.calls if c[0] == method]


@pytest.fixture
def vss(monkeypatch):
    fake = FakeVss()
    monkeypatch.setattr(sync, "_call", fake)
    return fake


def reconcile(*cameras, reachable=True):
    asyncio.run(sync._reconcile(None, [HOST], [detected(*cameras, reachable=reachable)]))
    return sync._hosts[HOST]


def feed(camera, state="running", url=None, tags=None):
    name = uav_naming.stream_name(HOST, camera)
    return {
        "stream_id": f"s-{camera}",
        "stream_name": name,
        "state": state,
        "tags": tags or ["uav", HOST, camera, name],
        "stream_url": url or f"rtsp://{HOST}:8555/{camera}",
    }


def test_a_new_camera_is_registered_once_with_its_four_tags(vss):
    state = reconcile("front")
    post = vss.verbs("POST")
    assert len(post) == 1
    body = post[0][2]
    assert body["stream_url"] == f"rtsp://{HOST}:8555/front" and body["tags"][:3] == ["uav", HOST, "front"] and len(body["tags"]) == 4
    assert [s["camera"] for s in state["streams"]] == ["front"] and state["last_error"] is None and state["last_sync"]


def test_feeds_of_cameras_from_an_earlier_mode_stay_searchable_but_are_not_listed_or_counted(vss):
    """After switching from the standalone cameras (front/bottom/back) to the SDK ones, the old stopped feeds are not "live indexing"."""
    vss.streams = [feed("front", "paused"), feed("bottom", "error")]
    state = reconcile("nadir")
    assert [s["camera"] for s in state["streams"]] == ["nadir"]
    assert {s["stream_name"] for s in vss.streams} >= {uav_naming.stream_name(HOST, "front"), uav_naming.stream_name(HOST, "bottom")}, "nothing was deleted"


def test_a_second_pass_changes_nothing(vss):
    reconcile("front")
    vss.calls.clear()
    reconcile("front")
    assert [c for c in vss.calls if c[0] != "GET"] == []


def test_a_paused_feed_is_resumed_and_a_stopped_camera_is_paused(vss):
    vss.streams = [feed("front", "paused"), feed("gone", "running")]
    reconcile("front")
    patches = {c[1].rsplit("/", 1)[1]: c[2]["state"] for c in vss.verbs("PATCH")}
    assert patches == {"s-front": "running", "s-gone": "paused"}


def test_a_feed_that_moved_is_deleted_and_registered_again(vss):
    vss.streams = [feed("front", url=f"rtsp://{HOST}:9999/front")]
    reconcile("front")
    assert len(vss.verbs("DELETE")) == 1 and len(vss.verbs("POST")) == 1


def test_a_duplicate_stream_with_the_same_source_url_is_removed_before_slots_are_given_out(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    duplicate = {"stream_id": "dup", "stream_name": "manual-copy", "stream_url": f"rtsp://{HOST}:8555/front", "state": "running", "tags": []}
    vss.streams = [duplicate]
    reconcile("front")
    assert [c[1] for c in vss.verbs("DELETE")] == ["/streams/dup"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "front")], "the canonical feed took the freed slot"


def test_cameras_beyond_the_live_stream_limit_are_queued_not_failed(vss, monkeypatch):
    monkeypatch.setattr(sync, "LIVE_STREAM_MAX", 1)
    state = reconcile("a", "b")
    assert len(vss.verbs("POST")) == 1
    by_camera = {s["camera"]: s["state"] for s in state["streams"]}
    assert sorted(by_camera.values()) == ["queued", "running"] and state["last_error"] is None


def test_a_vss_limit_lower_than_ours_queues_the_rest(vss):
    vss.limit = 1
    state = reconcile("a", "b")
    assert sorted(s["state"] for s in state["streams"]) == ["queued", "running"] and state["last_error"] is None


def test_a_failed_register_is_reported_and_does_not_stop_the_other_cameras(vss, monkeypatch):
    original = vss.__call__

    async def flaky(client, method, url, **kwargs):
        if method == "POST" and kwargs["json"]["tags"][2] == "a":
            raise RuntimeError("POST /streams -> 500: boom")
        return await original(client, method, url, **kwargs)

    monkeypatch.setattr(sync, "_call", flaky)
    state = reconcile("a", "b")
    assert "boom" in state["last_error"]
    assert [s["stream_name"] for s in vss.streams] == [uav_naming.stream_name(HOST, "b")]


@pytest.mark.parametrize("verb", ["DELETE", "PATCH"])
def test_a_failed_delete_or_pause_is_reported(vss, verb):
    vss.streams = [feed("a", url=f"rtsp://{HOST}:9999/a"), feed("gone", "running")]
    vss.fail[verb] = httpx.ConnectError("vss down")
    state = reconcile("a")
    assert state["last_error"] and "vss down" in state["last_error"]


def test_a_feed_of_a_host_nobody_tracks_any_more_is_paused(vss):
    other = "10.0.0.9"
    name = uav_naming.stream_name(other, "front")
    vss.streams = [
        {"stream_id": "orph", "stream_name": name, "state": "running", "tags": ["uav", other, "front", name], "stream_url": f"rtsp://{other}:8555/front"}
    ]
    uav_naming.register(name, other, "front")
    reconcile()
    assert [(c[1], c[2]["state"]) for c in vss.verbs("PATCH")] == [("/streams/orph", "paused")]


def test_an_unreachable_host_is_reported_and_keeps_its_feeds_for_now(vss):
    vss.streams = [feed("a")]
    state = reconcile("a", reachable=False)
    assert "not reachable" in state["last_error"] and vss.verbs("PATCH") == []


def test_run_once_records_a_vss_failure_on_every_tracked_host(monkeypatch):
    async def down(client, method, url, **kwargs):
        raise RuntimeError("GET /streams -> 503: unavailable")

    async def detector(host):
        return detected("a")

    @contextlib.asynccontextmanager
    async def client(**_):
        yield None

    sync.configure(detector, 8555)
    monkeypatch.setattr(sync, "_call", down)
    monkeypatch.setattr(vss_search, "_client", lambda **kw: client())
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert "unavailable" in sync._hosts[HOST]["last_error"] and sync._pass_count == before + 1


def test_run_once_with_no_tracked_host_does_nothing(monkeypatch):
    sync._hosts.clear()
    before = sync._pass_count
    asyncio.run(sync._run_once())
    assert sync._pass_count == before


def test_the_detector_timing_out_means_unreachable_not_an_error(monkeypatch):
    async def slow(host):
        await asyncio.sleep(5)

    sync.configure(slow, 8555)
    monkeypatch.setattr(sync, "DETECT_TIMEOUT_SECONDS", 0.01)
    assert asyncio.run(sync._detect(HOST)) == {"reachable": False, "cameras": []}


def test_detect_without_configuration_is_an_error(monkeypatch):
    monkeypatch.setattr(sync, "_detector", None)
    with pytest.raises(RuntimeError):
        asyncio.run(sync._detect(HOST))


# ── the API and the loop ───────────────────────────────────────────────────────


@pytest.fixture
def api(client, vss, monkeypatch):
    """The live-sync routes with search on, no background loop and a VSS that needs no network."""
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(sync, "_ensure_loop", lambda: None)
    monkeypatch.setattr(sync, "KICK_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(sync, "_priority_host", None)

    @contextlib.asynccontextmanager
    async def no_client(**_):
        yield None

    monkeypatch.setattr(vss_search, "_client", lambda **kw: no_client())
    return client


def test_the_live_sync_routes_are_not_found_when_search_is_off(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/live-sync").status_code == 404
    assert client.post("/api/search/live-sync", json={"host": HOST}).status_code == 404
    assert client.delete("/api/search/live-sync").status_code == 404


def test_starting_tracks_the_host_and_gives_its_tab_priority(api):
    reply = api.post("/api/search/live-sync", json={"host": "10.0.0.8"})
    assert reply.status_code == 200 and sync._priority_host == "10.0.0.8" and "10.0.0.8" in sync._hosts


def test_a_background_tab_is_tracked_without_taking_the_priority(api):
    api.post("/api/search/live-sync", json={"host": "10.0.0.8"})
    api.post("/api/search/live-sync", json={"host": "10.0.0.9", "background": True})
    assert sync._priority_host == "10.0.0.8" and "10.0.0.9" in sync._hosts


@pytest.mark.parametrize("body", [{}, {"host": ""}, {"host": "a b"}, {"host": "$(id)"}, {"host": "x" * 300}])
def test_a_bad_host_is_refused(api, body):
    assert api.post("/api/search/live-sync", json=body).status_code == 422


def test_stopping_a_host_pauses_its_running_feeds_and_forgets_it(api, vss):
    other = uav_naming.stream_name("10.0.0.9", "front")
    vss.streams = [feed("front"), feed("back", "paused"), {"stream_id": "o", "stream_name": other, "state": "running", "stream_url": "x", "tags": []}]
    sync._priority_host = HOST
    reply = api.request("DELETE", "/api/search/live-sync", json={"host": HOST})
    assert reply.status_code == 200 and HOST not in sync._hosts and sync._priority_host is None
    assert [(c[1], c[2]["state"]) for c in vss.verbs("PATCH")] == [("/streams/s-front", "paused")]


def test_stopping_a_host_survives_a_vss_failure(api, vss):
    vss.fail["GET"] = httpx.ConnectError("vss down")
    assert api.request("DELETE", "/api/search/live-sync", json={"host": HOST}).status_code == 200
    assert HOST not in sync._hosts


def test_stopping_an_untracked_host_changes_nothing(api, vss):
    assert api.request("DELETE", "/api/search/live-sync", json={"host": "10.0.0.77"}).status_code == 200
    assert HOST in sync._hosts and vss.calls == []


def test_stopping_without_a_host_stops_tracking_every_host(api, vss):
    sync._hosts["10.0.0.9"] = sync._new_host_state()
    assert api.delete("/api/search/live-sync").status_code == 200
    assert sync._hosts == {}


def test_the_status_lists_tracked_hosts_and_the_capacity(api):
    data = api.get("/api/search/live-sync").json()
    assert HOST in str(data) and data["capacity"]["limit"] == sync.LIVE_STREAM_MAX


def test_a_host_never_synced_or_with_a_starting_feed_is_settling():
    assert sync._settling() is True
    sync._hosts[HOST].update(last_sync="now", streams=[{"state": "running"}])
    assert sync._settling() is False
    sync._hosts[HOST]["streams"] = [{"state": "starting"}]
    assert sync._settling() is True


def test_the_loop_survives_a_crashing_pass_and_keeps_going(monkeypatch):
    passes = []

    async def one_pass():
        passes.append(1)
        if len(passes) == 1:
            raise ValueError("bad pass")

    async def stop_after_two(_seconds):
        if len(passes) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(sync, "_run_once", one_pass)
    monkeypatch.setattr(sync.asyncio, "sleep", stop_after_two)
    monkeypatch.setattr(sync, "FAST_SYNC_SECONDS", 0.01)
    monkeypatch.setattr(sync, "SYNC_INTERVAL_SECONDS", 0.01)

    async def go():
        sync._kick.set()
        await sync._loop()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(go())
    assert len(passes) == 2


def test_only_one_loop_runs_however_often_a_tab_asks(monkeypatch):
    async def idle():
        await asyncio.Event().wait()

    monkeypatch.setattr(sync, "_loop", idle)
    monkeypatch.setattr(sync, "_task", None)

    async def go():
        sync._ensure_loop()
        first = sync._task
        sync._ensure_loop()
        same = sync._task is first
        first.cancel()
        return same

    assert asyncio.run(go()) is True
