"""Slow work must leave the health probes responsive, and each request its own
time zone: a dashboard's cell and the chart form's preview, which run on the
render workers (at most `_RENDER_WORKERS` at once, to bound their memory), and
the filter panel's requests, which are plain routes in FastAPI's thread pool."""

import asyncio
import threading

import httpx
import pytest

from fireflyer import when
from fireflyer.web import app as app_mod


_YAML = """name: Probe test
charts:
  n: {type: number, dataset: d, title: Count}
layout:
  - ["@40", "n"]
datasets:
  d: |
    value
    1
"""


# A chart's edit form, as the modal posts it: the chart drawn as it would save.
_FORM = {"cid": "n", "type": "number", "dataset": "d", "title": "Count"}


@pytest.mark.parametrize("phase", ["load", "prepare", "render", "preview", "filter_edit", "filter_fields", "filter_values"])
def test_slow_cells_leave_probes_responsive_and_keep_request_context(
    phase, monkeypatch, app_state,
):
    app_state("authenticator", None)
    monkeypatch.setattr(app_mod, "_check_backends", lambda: None)
    target, name = {
        "load": (app_mod, "_stored_yaml"),
        "prepare": (app_mod, "_dashboard_for"),
        "render": (app_mod.Dashboard, "render_cell"),
        "preview": (app_mod.Dashboard, "render_cell"),
        "filter_edit": (app_mod.config_edit, "filter_fields_for"),
        "filter_fields": (app_mod.config_edit, "filter_fields_for"),
        "filter_values": (app_mod.config_edit, "filter_values_for"),
    }[phase]
    path, form = ("/chart/config/preview", _FORM) if phase == "preview" else ("/dashboard/cell", {"cid": "n"})
    expected = "fireflyer-number"
    if phase.startswith("filter_"):
        path = "/filter/" + phase.removeprefix("filter_")
        form = {"filter_dataset": "d", "cid": "n", "filter_column": "value"}
        expected = "filter_value" if phase == "filter_values" else "ff-filter"
    original = getattr(target, name)
    started, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    active = peak = 0
    zones_seen = set()

    def blocked(*args, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            zones_seen.add(when.zone())
        started.set()
        try:
            release.wait(10)
            return original(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(target, name, blocked)
    # More requests than render workers, so the limit is reached.
    zones = {"Europe/Kyiv", "America/New_York", "UTC", "Asia/Tokyo", "Europe/Lisbon", "Australia/Sydney"}

    async def exercise():
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            cells = [asyncio.create_task(client.post(
                path, data={"yaml_text": _YAML, **form},
                headers={"X-FF-Zone": zone},
            )) for zone in sorted(zones)]
            try:
                assert await asyncio.to_thread(started.wait, 4), "cell work never started"
                for probe in ("/healthz", "/ready"):
                    response = await client.get(probe)
                    assert response.status_code == 200
                assert not release.is_set(), "health probes waited for blocked cell work"
            finally:
                release.set()
                responses = await asyncio.gather(*cells)
            assert all(response.status_code == 200 for response in responses)
            assert all(expected in response.text for response in responses)

    # An independent thread releases a broken event-loop implementation too,
    # so the regression fails instead of hanging the suite.
    watchdog = threading.Timer(5, release.set)
    watchdog.start()
    try:
        asyncio.run(exercise())
    finally:
        release.set()
        watchdog.cancel()
    if not phase.startswith("filter_"):
        assert peak == app_mod._RENDER_WORKERS, "more renders ran at once than the render workers"
    assert zones_seen == zones, "a cell lost or inherited another request's time zone"
