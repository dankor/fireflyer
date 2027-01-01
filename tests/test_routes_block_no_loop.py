"""No route blocks the event loop. A route that reads the database, S3 or a
dataset, or hashes a password, is a plain `def`: FastAPI runs it in its thread
pool, and every other request (the health probes too) goes on. Only a route
that waits on something itself is `async def`."""

import inspect

from fastapi.routing import APIRoute

from fireflyer.web import app as app_mod

# Each waits: on nothing (/healthz, so it answers when the pool is full), on
# the probes' threads (/ready), or on the render workers or a thread (the rest).
ASYNC_ROUTES = {"/healthz", "/ready", "/chat", "/dashboard/cell", "/chart/config/preview"}


def test_only_the_routes_that_wait_are_async():
    routes = [r for r in app_mod.app.routes if isinstance(r, APIRoute)]
    assert len(routes) > 90
    found = {r.path for r in routes if inspect.iscoroutinefunction(r.endpoint)}
    assert found == ASYNC_ROUTES, (
        "a new `async def` route runs its work on the event loop: make it a plain `def`"
    )
