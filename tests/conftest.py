import re
import zoneinfo
from pathlib import Path
from urllib.parse import quote_plus

import pytest

# Timezone data from the `tzdata` package (a dependency), never the
# machine's files: Polars computes datetimes with its own data, but hands them
# to Python with a `ZoneInfo` — and a machine whose UTC file is wrong shifts
# them (`14:14:03+03:00` for `14:14:03` UTC). The same result on every machine.
try:
    import tzdata  # noqa: F401
except ImportError:
    raise SystemExit('the tests need the tzdata package: pip install -e ".[test]"')
zoneinfo.reset_tzpath(())
zoneinfo.ZoneInfo.clear_cache()

DATA_DIR = Path(__file__).parent / "data"
SNAPSHOTS_DIR = Path(__file__).parent / "snapshots"

# The dataset path is absolute (from `orders_csv`), so it embeds the machine's
# checkout location into rendered HTML — raw in dashboard YAML, URL-encoded in
# table/map htmx query strings, and (because the table/map DOM id is a SHA-1 of
# the chart config, path included) in those ids too. Normalize all three forms
# to stable tokens so snapshots are portable across machines (local macOS vs
# Linux CI); the production output is unchanged.
_DATA_TOKEN = "<TEST_DATA>"
_DATA_ABS = str(DATA_DIR)
_CHART_ID_RE = re.compile(r"(fireflyer-(?:table|map)-)[0-9a-f]{10}")


def _portable(text: str) -> str:
    text = text.replace(_DATA_ABS, _DATA_TOKEN).replace(
        quote_plus(_DATA_ABS), _DATA_TOKEN
    )
    return _CHART_ID_RE.sub(r"\1<ID>", text)


@pytest.fixture
def app_state():
    """`app_state(name, value)`: set `app.state.<name>` for one test, put back
    after it. Not `monkeypatch.setattr`: since pytest 9.2 it takes the old value
    from the instance `__dict__`, and Starlette keeps `app.state` in a dict of
    its own — so the undo deleted the attribute instead of restoring it."""
    from fireflyer.web import app as app_mod

    saved = {}

    def put(name, value):
        saved.setdefault(name, getattr(app_mod.app.state, name))
        setattr(app_mod.app.state, name, value)

    yield put
    for name, value in saved.items():
        setattr(app_mod.app.state, name, value)


@pytest.fixture(autouse=True)
def _roles_in_memory(app_state):
    """Roles live in a database the app opens on first use — a file under
    FIREFLYER_DATA. Each test gets a fresh in-memory one instead, so the suite
    writes no file and no test sees another's roles."""
    from fireflyer.web.portal import RoleStore

    app_state("roles", RoleStore(":memory:"))


@pytest.fixture(autouse=True)
def _connections_in_memory(app_state):
    """Connections live beside the roles: a fresh in-memory store per test."""
    from fireflyer.connections import ConnectionStore

    app_state("connections", ConnectionStore(":memory:"))


@pytest.fixture(autouse=True)
def _assistant_off(monkeypatch):
    """The machine's own AI key (`.env`) never turns the assistant on in a
    test — CI has none. A test that wants it sets `CHAT_ENABLED` itself."""
    from fireflyer.web import app as app_mod

    monkeypatch.setattr(app_mod, "CHAT_ENABLED", False)


@pytest.fixture
def orders_csv() -> str:
    return str(DATA_DIR / "orders.csv")


@pytest.fixture
def orders_parquet() -> str:
    """Datasets are Parquet now; charts scan this. Path lives under DATA_DIR so
    the snapshot fixture normalizes it (and the SHA chart ids) the same way."""
    return str(DATA_DIR / "orders.parquet")


@pytest.fixture
def csv_to_parquet(tmp_path):
    """Write ad-hoc CSV text as Parquet (charts scan Parquet) and return the
    path. For tests that build their own data and assert on structure, not a
    snapshot."""
    import io

    import polars as pl

    def make(csv_text: str, name: str = "d") -> str:
        path = tmp_path / f"{name}.parquet"
        pl.read_csv(io.BytesIO(csv_text.encode())).write_parquet(path)
        return str(path)

    return make


@pytest.fixture
def snapshot(request):
    """Compare a string against tests/snapshots/<test_name>.html.

    Set UPDATE_SNAPSHOTS=1 to regenerate.
    """
    import os

    SNAPSHOTS_DIR.mkdir(exist_ok=True)
    path = SNAPSHOTS_DIR / f"{request.node.name}.html"

    def check(actual: str) -> None:
        actual = _portable(actual)
        if os.environ.get("UPDATE_SNAPSHOTS") or not path.exists():
            path.write_text(actual)
            return
        expected = path.read_text()
        assert actual == expected, f"snapshot mismatch ({path})"

    return check


def panel_rows(html):
    """The filter panel's rows as `(source role, source name, column, op,
    values)` — what a viewer reads, minus the icons."""
    from html import unescape

    def text(fragment):
        return unescape(" ".join(re.sub(r"<[^>]+>", " ", fragment).split()))

    out = []
    for role, body in re.findall(r'<tr class="src-(\w+)">(.*?)</tr>', html, re.S):
        out.append((
            role,
            text(re.search(r'<span class="tip-name">(.*?)</span>', body, re.S).group(1)),
            text(re.search(r'<span class="col-name"[^>]*>(.*?)</span>', body, re.S).group(1)),
            text(re.search(r'<td class="op"[^>]*>(.*?)</td>', body, re.S).group(1)),
            text(re.search(r'<td class="vals"[^>]*>(.*?)</td>', body, re.S).group(1)),
        ))
    return out
