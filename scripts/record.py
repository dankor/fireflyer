"""Record a use case's clip for docs/use-cases.md: `media/<scene>.webp`.

    pip install playwright pillow && python -m playwright install chromium
    python scripts/record.py users-roles --base http://127.0.0.1:8000

Drives a running app (portal mode for the scenes that need a login —
FIREFLYER_USER / FIREFLYER_PASSWORD, admin/admin by default) in a headless
browser and writes an animated WebP in the shape every clip shares: 960×540,
dark theme, a dot for the cursor, a short fade in from black, looping. A frame
is a screenshot, held for as long as it really showed, so the clip plays at the
pace the scene ran.

A scene is a function of a `Clip`; add one to `SCENES`. It starts from the
data already in the app, so seed what it shows first (and keep it tidy:
whatever the scene creates, it removes again before it starts).
"""

import argparse
import datetime
import io
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import yaml
from PIL import Image
from playwright.sync_api import sync_playwright

SIZE = {"width": 960, "height": 540}
MEDIA = Path(__file__).resolve().parent.parent / "media"
SEEDS = Path(__file__).resolve().parent / "scenes"        # the data some scenes seed
FADE_FRAMES = 8          # the fade in: this many frames from black …
FADE_MS = 60             # … each held this long
QUALITY = 80             # lossy WebP: the clips stay a few hundred KB

# The cursor, which a headless browser doesn't draw: the dot the clips show.
_CURSOR = """
addEventListener('DOMContentLoaded', () => {
  const dot = document.createElement('div');
  dot.id = 'ff-rec-cursor';
  dot.style.cssText = 'position:fixed;z-index:2147483647;width:12px;height:12px;margin:-6px 0 0 -6px;'
    + 'border-radius:50%;background:#d7f3fb;border:2px solid #20a7c9;pointer-events:none;'
    + 'left:' + (window.__ffCursor || [480, 300])[0] + 'px;top:' + (window.__ffCursor || [480, 300])[1] + 'px;'
    + 'transition:transform .12s';
  document.documentElement.appendChild(dot);
});
"""


class Clip:
    """The page, and the frames taken of it so far."""

    def __init__(self, page, base: str):
        self.page = page
        self.base = base.rstrip("/")
        self.frames: list[tuple[Image.Image, float]] = []   # (frame, when it was taken)
        self.at = (480, 300)
        self.cut = 0.0                                   # seconds of waiting cut from the clip

    # --- frames ---

    def snap(self) -> None:
        shot = self.page.screenshot(type="png")
        self.frames.append((Image.open(io.BytesIO(shot)).convert("RGB"), time.monotonic() - self.cut))

    def hold(self, seconds: float) -> None:
        """Keep filming for `seconds` — what the viewer reads, or watches settle."""
        end = time.monotonic() + seconds
        self.snap()
        while time.monotonic() < end:
            self.snap()

    def wait_for(self, selector: str, shown: float = 1.2, timeout: float = 120) -> None:
        """Wait for `selector` — a slow answer, the assistant's — filming only
        its first `shown` seconds: the rest of the wait is cut from the clip."""
        self.hold(shown)
        start = time.monotonic()
        self.page.wait_for_selector(selector, timeout=timeout * 1000)
        self.cut += time.monotonic() - start

    # --- the viewer's hand ---

    def goto(self, path: str) -> None:
        self.page.goto(self.base + path)
        self.page.wait_for_load_state("networkidle")
        self._dot()

    def move(self, selector: str, steps: int = 12) -> None:
        box = self.page.locator(selector).first.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        x0, y0 = self.at
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)                      # ease in and out
            self.at = (x0 + (x - x0) * t, y0 + (y - y0) * t)
            self.page.mouse.move(*self.at)
            self._dot()
            self.snap()

    def click(self, selector: str, settle: float = 0.4) -> None:
        self.move(selector)
        self._dot(press=True)
        self.page.locator(selector).first.click()
        self._dot()
        self.hold(settle)

    def tap(self, selector: str, settle: float = 0.4) -> None:
        """A click where the cursor lands, as a hand makes it — no scrolling
        first, unlike a locator's click: a panel kept on screen (the filter
        badge's) stays where it is, and a control lit by hovering is hit."""
        self.move(selector)
        self._dot(press=True)
        self.page.mouse.click(*self.at)
        self._dot()
        self.hold(settle)

    def type(self, text: str, per_key: float = 0.07) -> None:
        for ch in text:
            self.page.keyboard.type(ch)
            self.hold(per_key)

    def press(self, key: str, settle: float = 0.3) -> None:
        self.page.keyboard.press(key)
        self.hold(settle)

    def _dot(self, press: bool = False) -> None:
        self.page.evaluate(
            """([x, y, press]) => {
                 window.__ffCursor = [x, y];
                 const dot = document.getElementById('ff-rec-cursor');
                 if (!dot) return;
                 // A modal dialog is in the top layer, over everything else:
                 // the dot rides inside it while one is open.
                 const host = document.querySelector('dialog[open]') || document.documentElement;
                 if (dot.parentNode !== host) host.appendChild(dot);
                 dot.style.left = x + 'px'; dot.style.top = y + 'px';
                 dot.style.transform = press ? 'scale(.7)' : '';
               }""",
            [*self.at, press],
        )

    # --- the file ---

    def save(self, path: Path) -> int:
        frames = [f for f, _ in self.frames]
        durations = [max(20, int((b - a) * 1000)) for (_, a), (_, b) in zip(self.frames, self.frames[1:])]
        durations.append(1500)                           # the last frame lingers before the loop
        black = Image.new("RGB", frames[0].size)
        fade = [Image.blend(black, frames[0], i / FADE_FRAMES) for i in range(FADE_FRAMES)]
        frames, durations = fade + frames, [FADE_MS] * FADE_FRAMES + durations
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations,
                       loop=0, quality=QUALITY, method=6)
        return path.stat().st_size


def _login(clip: Clip) -> None:
    clip.page.goto(clip.base + "/login")
    if "/login" not in clip.page.url:
        return                                           # no login: not portal mode
    clip.page.fill("input[name=username]", os.environ.get("FIREFLYER_USER", "admin"))
    clip.page.fill("input[name=password]", os.environ.get("FIREFLYER_PASSWORD", "admin"))
    clip.page.press("input[name=password]", "Enter")
    clip.page.wait_for_load_state("networkidle")


# --- scenes ----------------------------------------------------------------------


def users_roles(clip: Clip) -> None:
    """docs/use-cases.md → "Add users and their roles" (portal mode). Needs a
    `viewer` role with filtered access to a dataset a dashboard reads, so
    viewing as the new user shows the narrowing; makes the user `carol`."""
    page = clip.page
    page.goto(clip.base + "/users")
    old = page.locator("button[title=Edit][data-name=carol]")
    if old.count():
        page.request.post(f"{clip.base}/users/{old.first.get_attribute('data-id')}/delete")

    clip.goto("/users")
    clip.hold(1.2)
    clip.click("th.actions button")
    clip.type("carol")
    clip.click("#user-form input[name=first_name]", settle=0.1)
    clip.type("Carol")
    clip.click("#user-form input[name=last_name]", settle=0.1)
    clip.type("Diaz")
    clip.click("#user-form input[name=email]", settle=0.1)
    clip.type("carol@example.com", per_key=0.04)
    clip.click("#user-form input[name=password]", settle=0.1)
    clip.type("carol-pass-1", per_key=0.05)
    clip.click(".ff-multi-box", settle=0.8)
    clip.type("vie", per_key=0.12)
    clip.press("Enter", settle=0.5)
    for _ in "vie":                                       # the whole list again: admin struck out
        clip.press("Backspace", settle=0.08)
    clip.move(".ff-multi-item:has(input[data-name=admin])")
    clip.hold(1.4)
    clip.press("Escape")
    clip.click("#user-form button.ok", settle=1.4)

    # …and the dashboard as carol sees it, through her role.
    clip.click(".ff-switch a[href='/']", settle=0.6)
    clip.click(".dash-table a.name", settle=1.2)
    clip.click("#ff-role summary", settle=0.4)
    clip.click(".ff-role-kinds button[data-kind=user]", settle=0.3)
    clip.type("car", per_key=0.12)
    clip.press("Enter", settle=2.4)


def groups(clip: Clip) -> None:
    """docs/use-cases.md → "Share across groups" (portal mode), signed in as
    bob (FIREFLYER_USER=bob). Needs alice's dashboard "Alice report" on her
    `orders`, shared with a role bob holds through filters; makes bob's "My
    copy"."""
    page = clip.page
    page.request.post(f"{clip.base}/d/_bob/My%20copy/delete")

    clip.goto("/d/_bob")
    clip.hold(1.2)
    clip.click("#ff-group summary", settle=0.6)
    clip.click("#ff-group .ff-group-kinds button[data-kind=personal]", settle=0.5)  # opens on shared
    clip.click("#ff-group a[href='/d/_alice']", settle=1.0)
    clip.click(".dash-table a.name:has-text('Alice report')", settle=2.6)   # view-only, his rows
    clip.click(".ff-back", settle=0.8)
    clip.click("button[title=Clone][data-name='Alice report']", settle=0.4)
    page.fill("#clone-name", "")
    clip.type("My copy")
    clip.click("#clone-form button.ok", settle=2.0)                         # his own, to edit
    clip.click("#ff-modes button[data-mode=code]", settle=2.4)               # reading `_alice:orders`


def edit_chart(clip: Clip) -> None:
    """docs/use-cases.md → "Edit a chart with UI" (local paths mode, the `demo`
    path's "Orders overview", its Orders tab): the "big orders" table's form
    beside its preview, which follows every change — a new title and
    description, a column dragged to the front and one removed — and is live:
    its filter button shows the description and the chart's filter. Cancels
    at the end, so the file in git is untouched."""
    page = clip.page
    clip.goto("/d/demo/orders-overview")
    clip.hold(0.8)
    clip.click("#ff-modes button[data-mode=edit]", settle=0.5)
    clip.click(".fireflyer-tab[data-tab-name=Orders]", settle=1.4)
    # The pencil shows on hover: a click where the cursor is, as a hand makes
    # it (a locator's click checks the spot first, before the hover lit it).
    cell = ".fireflyer-dashboard-cell[data-cid=big_orders]"
    clip.move(cell)
    clip.hold(0.3)
    clip.move(f"{cell} .fireflyer-edit-btn")
    page.mouse.click(*clip.at)
    page.wait_for_selector(".ff-modal-preview .ff-preview-board")
    clip.hold(1.4)

    clip.click("#ff-modal-form input[name=title]", settle=0.2)
    page.keyboard.press("ControlOrMeta+A")
    clip.type("Big orders")
    clip.click("#ff-modal-form input[name=description]", settle=0.2)
    clip.type("Orders worth 150 to 450, the biggest first.", per_key=0.04)
    clip.hold(1.2)                                                    # the title follows

    columns = ".ff-list[data-name=columns]"
    page.locator(f"{columns} .ff-list-item[data-value=channel]").scroll_into_view_if_needed()
    clip.hold(0.6)
    clip.move(f"{columns} .ff-list-item[data-value=amount] .ff-list-grip")   # amount to the front
    page.mouse.down()
    clip.move(f"{columns} .ff-list-item[data-value=order_day] .ff-list-name", steps=18)
    page.mouse.up()
    clip.hold(1.6)
    clip.click(f"{columns} .ff-list-item[data-value=channel] .ff-list-del", settle=1.6)

    clip.click(".ff-modal-preview .fireflyer-filter-indicator summary", settle=3.0)  # it's live
    clip.click(".ff-modal-preview .fireflyer-filter-indicator summary", settle=0.4)
    clip.click("#ff-modal-form .ff-cancel", settle=0.8)


# --- filtering while viewing: a clip per kind of column ----------------------------
#
# Each on the demo path's "Orders overview" in view mode, typed into a chart's
# badge: pick the column, the operator, the values, then +. Viewer state only —
# nothing is saved, and each recording starts from a fresh page.

_BADGE = ".fireflyer-filter-indicator"
_ORDERS_KPI = f".fireflyer-dashboard-cell:has-text('Orders') {_BADGE}"
_ALL_ORDERS = f".fireflyer-dashboard-cell:has-text('All orders') {_BADGE}"


def _open(clip: Clip, badge: str, settle: float = 0.6) -> None:
    clip.tap(f"{badge} > summary", settle=settle)


def _column(clip: Clip, badge: str, column: str, op: str | None = None) -> None:
    """Pick `column` in the badge's bottom row (and `op`, when not `=`)."""
    form = f"{badge} form.fireflyer-filter-add"
    clip.tap(f"{form} .ff-colpick > summary", settle=0.5)
    item = clip.page.locator(f"{form} .ff-colpick-item[data-column='{column}']").first
    item.evaluate("e => e.scrollIntoView({block: 'nearest'})")     # within the list only
    clip.hold(0.3)
    clip.tap(f"{form} .ff-colpick-item[data-column='{column}']", settle=0.2)
    clip.page.wait_for_selector(f"{form} input[name=filter_column][value='{column}']", state="attached")
    clip.hold(0.6)
    if op:
        _operator(clip, form, op)


def _operator(clip: Clip, form: str, op: str) -> None:
    clip.move(f"{form} select[name=filter_op]")
    clip.page.locator(f"{form} select[name=filter_op]").first.select_option(op)
    clip.hold(0.8)


def _tick(clip: Clip, badge: str, *values: str) -> None:
    for value in values:
        clip.tap(f"{badge} form.fireflyer-filter-add label.ff-filter-choice:has(input[value='{value}'])", settle=0.3)


def _add(clip: Clip, badge: str) -> None:
    """+ (or ✓ for an edit): the dashboard redraws, the badge stays open."""
    clip.tap(f"{badge} form.fireflyer-filter-add button[type=submit]", settle=1.4)


def _look(clip: Clip, badge: str, seconds: float = 2.2) -> None:
    """Close the badge to see the dashboard it narrowed."""
    _open(clip, badge, settle=seconds)


def _edit_to_not_in(clip: Clip, badge: str) -> None:
    """The filter's pencil, `≠` for `=`, ✓: the rows the first one left out."""
    _open(clip, badge)
    clip.tap(f"{badge} tr.is-editable .vals", settle=0.8)
    _operator(clip, f"{badge} form.fireflyer-filter-add", "ni")
    _add(clip, badge)
    _look(clip, badge, 2.6)


def _all_orders(clip: Clip) -> None:
    """The Orders tab, scrolled to its every-column table (gift, tags shown)."""
    clip.tap(".fireflyer-tab[data-tab-name=Orders]", settle=1.4)
    clip.page.evaluate("""() => {
        const cell = [...document.querySelectorAll('.fireflyer-dashboard-cell')]
          .find(c => c.textContent.includes('All orders'));
        const pane = document.querySelector('.pane-body');
        pane.scrollTop += cell.getBoundingClientRect().top - 96;   // under the tab bar
    }""")
    clip.hold(1.0)


def filter_text(clip: Clip) -> None:
    """docs/use-cases.md → "Filter text": channel = partner, phone, then ≠."""
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.2)
    _open(clip, _ORDERS_KPI)
    _column(clip, _ORDERS_KPI, "channel")
    _tick(clip, _ORDERS_KPI, "partner", "phone")
    _add(clip, _ORDERS_KPI)
    _look(clip, _ORDERS_KPI)
    _edit_to_not_in(clip, _ORDERS_KPI)


def filter_number(clip: Clip) -> None:
    """docs/use-cases.md → "Filter numbers": amount from 100 to 300, both included."""
    page = clip.page
    form = f"{_ORDERS_KPI} form.fireflyer-filter-add"
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.2)
    _open(clip, _ORDERS_KPI)
    _column(clip, _ORDERS_KPI, "amount", "between")
    page.wait_for_selector(f"{form} input[name=filter_low]")
    clip.tap(f"{form} input[name=filter_low]", settle=0.2)
    clip.type("100", per_key=0.12)
    clip.tap(f"{form} input[name=filter_high]", settle=0.2)
    clip.type("300", per_key=0.12)
    clip.hold(1.0)                                                   # the slider follows
    _add(clip, _ORDERS_KPI)
    _look(clip, _ORDERS_KPI, 2.8)


def filter_date(clip: Clip) -> None:
    """docs/use-cases.md → "Filter dates": the demo's date default (`month-1m`
    to `now`, its days faint beside it) edited — a click on its row opens the
    picker — to the last 7 days (a quick option, which moves with the clock),
    then changed on the calendars: the left one sets the start, the right one
    the end."""
    page = clip.page
    form = f"{_ORDERS_KPI} form.fireflyer-filter-add"
    row = f"{_ORDERS_KPI} .fireflyer-filter-table tr.is-editable:has-text('Order day') .vals"
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.2)
    # Up a little, so the picker fits the clip's height.
    page.evaluate("document.querySelector('.pane-body').scrollTop = 40")
    clip.hold(0.4)
    _open(clip, _ORDERS_KPI, settle=1.0)
    clip.tap(row, settle=1.4)                                         # the picker, open
    clip.tap(f"{form} .ff-cal-preset:has-text('Last 7 days')", settle=1.2)
    _add(clip, _ORDERS_KPI)
    _look(clip, _ORDERS_KPI, 2.4)                                    # the bars are those days
    _open(clip, _ORDERS_KPI)
    clip.tap(row, settle=1.0)
    clip.tap(f"{form} .ff-cal-month[data-side=left] .ff-cal-nav[aria-label='Previous month']", settle=0.8)
    clip.tap(f"{form} .ff-cal-month[data-side=left] .ff-cal-day >> text='1'", settle=0.8)
    clip.tap(f"{form} .ff-cal-month[data-side=right] .ff-cal-day >> text='14'", settle=1.2)
    _add(clip, _ORDERS_KPI)
    _look(clip, _ORDERS_KPI, 3.0)


def filter_default(clip: Clip) -> None:
    """docs/use-cases.md → "Open with default filters": the pinned defaults,
    every filter removed, the defaults back; then in edit mode the date
    default changed to last month, which code mode shows under `filters:`
    (not saved)."""
    page = clip.page
    form = f"{_ORDERS_KPI} form.fireflyer-filter-add"
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.2)
    _open(clip, _ORDERS_KPI, settle=1.4)                             # the pinned default
    clip.tap(f"{_ORDERS_KPI} .fireflyer-filter-all[title='Remove all filters']", settle=2.0)
    clip.tap(f"{_ORDERS_KPI} .fireflyer-filter-all[title='Back to the default filters']", settle=2.0)
    _look(clip, _ORDERS_KPI, 0.8)
    clip.click("#ff-modes button[data-mode=edit]", settle=0.8)
    _open(clip, _ORDERS_KPI)
    clip.tap(f"{_ORDERS_KPI} .fireflyer-filter-table tr.is-editable:has-text('Order day') .vals", settle=1.2)
    clip.tap(f"{form} .ff-cal-preset:has-text('Last month')", settle=1.0)
    _add(clip, _ORDERS_KPI)
    _look(clip, _ORDERS_KPI, 1.4)
    clip.click("#ff-modes button[data-mode=code]", settle=0.4)
    page.evaluate("""() => {
        // Wide enough to read the filter lines whole.
        document.querySelector('.layout').style.setProperty('--panel-w', '600px');
        const view = document.getElementById('code').cmView;
        const at = view.state.doc.toString().indexOf('filters:');
        view.scrollDOM.scrollTop = view.lineBlockAt(at).top - 60;
    }""")
    clip.hold(3.0)


def filter_yes_no(clip: Clip) -> None:
    """docs/use-cases.md → "Filter yes / no": gift = true, in the every-column table."""
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.0)
    _all_orders(clip)
    _open(clip, _ALL_ORDERS)
    _column(clip, _ALL_ORDERS, "gift")
    _tick(clip, _ALL_ORDERS, "true")
    _add(clip, _ALL_ORDERS)
    _look(clip, _ALL_ORDERS, 3.0)


def filter_list(clip: Clip) -> None:
    """docs/use-cases.md → "Filter a list": tags = promo (a list holding it),
    then ≠ (holding none — an order with no tags too)."""
    clip.goto("/d/demo/orders-overview")
    clip.hold(1.0)
    _all_orders(clip)
    _open(clip, _ALL_ORDERS)
    _column(clip, _ALL_ORDERS, "tags")
    _tick(clip, _ALL_ORDERS, "promo")
    _add(clip, _ALL_ORDERS)
    _look(clip, _ALL_ORDERS, 2.6)
    _edit_to_not_in(clip, _ALL_ORDERS)


def _fast(clip: Clip, text: str, chunk: int = 5) -> None:
    """Type `text` a few keys a frame: long text without a frame a key."""
    for i in range(0, len(text), chunk):
        clip.page.keyboard.type(text[i:i + chunk])
        clip.hold(0.06)


def _dialog(clip: Clip, button: str) -> None:
    """Open a list page's dialog from its head, the page put back where it was:
    at 960 px a list is wider than the clip, and the click scrolls it."""
    clip.click(button, settle=0.1)
    clip.page.evaluate("window.scrollTo(0, 0)")
    clip.hold(0.3)


def dataset_query(clip: Clip) -> None:
    """docs/use-cases.md → "Read a dataset from a database" (portal mode, the
    Docker compose's Postgres): a connection `server` to its `postgres`
    database — not Fireflyer's own, which only `internal` reads — then a dataset
    `databases` from a query on it, refreshed. Removes both first."""
    page, base = clip.page, clip.base
    page.request.post(f"{base}/datasets/_admin/databases/delete")
    page.request.post(f"{base}/connections/server/delete")

    clip.goto("/connections")
    clip.hold(1.0)
    _dialog(clip, "th.actions button[title='New connection']")
    _fast(clip, "server", 3)
    clip.click("#conn-form textarea[name=description]", settle=0.1)
    _fast(clip, "The database server's own catalog")
    clip.click("#conn-form input[name=url]", settle=0.1)
    _fast(clip, "postgresql+psycopg://fireflyer@postgres:5432/postgres", 8)
    page.select_option("#conn-form select[name=password_env]", "PGPASSWORD")    # a variable's name
    clip.hold(0.6)
    clip.click(".conn-modes button[data-mode=code]", settle=1.8)      # the same, as YAML
    clip.click("#conn-form button.ok", settle=0.8)
    page.evaluate("window.scrollTo(0, 0)")
    clip.click("tr:has-text('server') button[title='Test the connection']", settle=1.4)
    page.evaluate("window.scrollTo(0, 0)")

    clip.click(".ff-switch a[href^='/datasets']", settle=0.6)
    _dialog(clip, "th.actions button[title='New dataset']")
    clip.click("#upload-dialog .ds-kinds button[data-kind=sql]", settle=0.6)     # CSV | SQL
    clip.click("#upload-dialog input[name=name]", settle=0.1)
    _fast(clip, "databases", 3)
    clip.click("#upload-dialog textarea[name=description]", settle=0.1)
    _fast(clip, "Every database on the server, and its size")
    page.select_option("#upload-dialog select[name=connection]", "server")
    clip.hold(0.4)
    clip.click("#upload-dialog .ff-sql .cm-content", settle=0.1)      # a code editor
    _fast(clip, "select datname as database, datallowconn as open,\n  pg_database_size(datname) as bytes\n", 6)
    clip.page.keyboard.press("Shift+Tab")                # Enter kept the line's indent
    _fast(clip, "from pg_database", 6)
    clip.hold(0.8)
    clip.click("#upload-dialog button.ok", settle=1.5)
    page.reload()
    page.wait_for_load_state("networkidle")
    clip._dot()
    clip.hold(2.0)                                       # typed columns: a number, a yes/no
    clip.click(".ds-item[data-key=bytes]", settle=1.6)              # a number, its range
    clip.click("#ds-modes button[data-mode=edit]", settle=0.4)
    clip.click(".ds-item-set", settle=2.4)                          # its SQL, in the dataset's entry
    clip.click("button[aria-label=Refresh]", settle=1.4)
    clip.click("#ds-history summary", settle=2.6)                   # the next version, from the query


def usage(clip: Clip) -> None:
    """docs/use-cases.md → "See how Fireflyer is used" (portal mode): the Fireflyer Usage
    dashboard in `_admin`, its activity, then its content. Refreshes the
    activity first, so it's up to date."""
    clip.page.request.post(f"{clip.base}/datasets/_admin/usage_activity/refresh")
    clip.goto("/d/_admin/Fireflyer%20Usage")
    clip.hold(3.0)
    clip.move(".fireflyer-tab[data-tab-name=Activity]")
    for top in (180, 360, 540, 800):                     # down the Activity tab, to the errors
        clip.page.evaluate(f"document.querySelector('.pane-body').scrollTo({{top: {top}, behavior: 'smooth'}})")
        clip.hold(1.8)
    clip.page.evaluate("document.querySelector('.pane-body').scrollTo({top: 0, behavior: 'smooth'})")
    clip.hold(0.6)
    clip.click(".fireflyer-tab[data-tab-name=Content]", settle=2.6)
    clip.page.evaluate("document.querySelector('.pane-body').scrollTo({top: 400, behavior: 'smooth'})")
    clip.hold(2.6)


def sso(clip: Clip) -> None:
    """docs/use-cases.md → "Sign in with single sign-on" (portal mode, with
    FIREFLYER_OIDC_* set). Needs a provider with a user `ann.lee`, password
    `ann-pass-123` — a local Keycloak at `keycloak:8080`, which the browser
    reaches with `--host-rules "MAP keycloak 127.0.0.1"`. Removes the user
    `ann.lee` first and signs out, so the scene shows them made."""
    page, base = clip.page, clip.base
    page.request.post(f"{base}/users/ann.lee/delete")
    page.request.post(f"{base}/logout")
    page.context.clear_cookies()

    clip.goto("/login")
    clip.hold(1.2)
    clip.click("a.sso", settle=1.2)                                   # to the provider
    clip.click("#username", settle=0.1)
    _fast(clip, "ann.lee", 3)
    clip.click("#password", settle=0.1)
    _fast(clip, "ann-pass-123", 4)
    clip.click("#kc-login", settle=1.6)                               # back, signed in: their own group
    clip.click("details.ff-profile summary", settle=1.6)              # who they are
    clip.hold(1.2)


# --- dictionaries: the demo's orders, and a dictionary of their channels -----------
#
# Portal mode, in `_admin`. Each scene seeds what it starts from through the
# app's own routes — the dictionary `channels` (scenes/channels.csv: no `phone`,
# so its orders are Unknown), the demo's `orders` uploaded and typed
# (scenes/orders.mapping.yaml) and the dashboard "Orders by channel" — after
# removing them, in the order the delete guards allow.

_DASHBOARD = "Orders by channel"


def _upload(clip: Clip, name: str, csv: bytes, description: str, kind: str = "regular") -> None:
    clip.page.request.post(f"{clip.base}/datasets/_admin/new", multipart={
        "name": name, "description": description, "delimiter": ",", "type": kind,
        "file": {"name": f"{name}.csv", "mimeType": "text/csv", "buffer": csv},
    })


def _orders_csv() -> bytes:
    """The demo's orders as an upload: its relative days (`day-69d`, which
    keep the demo recent) as the dates they are today — a dataset keeps
    fixed dates."""
    demo = yaml.safe_load((SEEDS.parent.parent / "demo/dashboards/orders-overview.yaml").read_text())
    today = datetime.date.today()

    lines = demo["datasets"]["orders"]["csv"].splitlines()
    out = [lines[0]]
    for line in lines[1:]:
        order, day, rest = line.split(",", 2)          # `day` is the second column
        back = re.fullmatch(r"day(?:-(\d+)d)?", day)
        if back:
            day = (today - datetime.timedelta(days=int(back.group(1) or 0))).isoformat()
        out.append(f"{order},{day},{rest}")
    return ("\n".join(out) + "\n").encode()


def _channels(clip: Clip, seed: bool = True, lookup: bool = False) -> None:
    """Remove the scenes' data; then, with `seed`, make it again — `orders`
    looking `channel` up in `channels` when `lookup`."""
    req, base = clip.page.request, clip.base
    req.post(f"{base}/d/_admin/{quote(_DASHBOARD)}/delete")
    req.post(f"{base}/datasets/_admin/orders/delete")
    req.post(f"{base}/datasets/_admin/channels/delete")
    if not seed:
        return
    _upload(clip, "channels", (SEEDS / "channels.csv").read_bytes(),
            "A name and a kind for each sales channel", "dictionary")
    _upload(clip, "orders", _orders_csv(), "One row per order, the last 70 days")
    mapping = (SEEDS / "orders.mapping.yaml").read_text()
    if lookup:
        mapping = mapping.replace("  channel: channel", "  channel: lookup(channel, channels)")
    req.post(f"{base}/datasets/_admin/orders/mapping", form={"mapping": mapping})
    req.post(f"{base}/d/_admin/new", form={"name": _DASHBOARD})
    req.post(f"{base}/d/_admin/{quote(_DASHBOARD)}/save",
             form={"yaml_text": (SEEDS / "orders-by-channel.yaml").read_text()})
    time.sleep(1.5)                                      # the builds run in the background


def _built(clip: Clip, limit: float = 20.0) -> None:
    """Film the dataset's page while it builds: it reloads itself on the new
    version, in view mode."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        clip.hold(0.3)
        try:
            if not clip.page.locator(".ds-spin").count():
                break
        except Exception:                                # navigating: the reload
            pass
    clip.page.wait_for_load_state("networkidle")
    clip._dot()
    clip.hold(0.4)


def dictionary_create(clip: Clip) -> None:
    """docs/use-cases.md → "Make a dictionary": `channels` from the New dataset
    dialog with the dictionary type, then its row limit down to 1 000."""
    page = clip.page
    _channels(clip, seed=False)
    clip.goto("/datasets/_admin")
    clip.hold(1.0)
    _dialog(clip, "th.actions button[title='New dataset']")
    _fast(clip, "channels", 3)
    clip.click("#upload-dialog textarea[name=description]", settle=0.1)
    _fast(clip, "A name and a kind for each sales channel")
    clip.click("#upload-dialog .ds-new-type button[data-type=dictionary]", settle=1.0)
    clip.move("#upload-dialog input[name=file]")
    page.set_input_files("#upload-dialog input[name=file]", files=[{
        "name": "channels.csv", "mimeType": "text/csv", "buffer": (SEEDS / "channels.csv").read_bytes(),
    }])
    clip.hold(0.8)
    clip.click("#upload-dialog button.ok", settle=1.0)
    page.reload()                                        # built: its columns, with examples
    page.wait_for_load_state("networkidle")
    clip._dot()
    clip.move("#ds-type-mark")
    clip.hold(2.0)
    clip.click("#ds-modes button[data-mode=edit]", settle=1.2)
    clip.click(".ds-row-limit-steps button[aria-label='÷10']", settle=0.6)
    clip.click(".ds-row-limit-steps button[aria-label='÷10']", settle=0.8)
    clip.click("#ds-save", settle=1.4)
    clip.click("#ds-modes button[data-mode=code]", settle=2.4)        # type: dictionary, row_limit: 1000


def dictionary_lookup(clip: Clip) -> None:
    """docs/use-cases.md → "Show names from a dictionary": the dashboard on the
    ids, `channel` made `lookup(channel, channels)`, the dashboard on names."""
    page = clip.page
    _channels(clip)
    dashboard = f"/d/_admin/{quote(_DASHBOARD)}"
    clip.goto(dashboard)
    clip.hold(2.4)                                       # the ids
    clip.goto("/datasets/_admin/orders")
    clip.hold(0.8)
    clip.click(".ds-item[data-key=channel]", settle=0.6)
    clip.click("#ds-modes button[data-mode=edit]", settle=0.6)
    field = ".ds-card [data-field=formula]"
    clip.click(field, settle=0.2)
    page.keyboard.press("ControlOrMeta+A")
    clip.type("lookup(channel, channels)", per_key=0.05)
    clip.hold(1.4)                                       # checked: a dictionary, its values
    clip.click("#ds-save", settle=0.2)
    _built(clip)
    clip.move(".ds-card:not([hidden]) a.ds-chip")       # the book: a link to the dictionary
    clip.hold(1.6)
    clip.goto(dashboard)
    clip.hold(3.4)                                       # the names, and Unknown


def filter_level(clip: Clip) -> None:
    """docs/use-cases.md → "Filter on a dictionary level": the revenue badge's
    column list, + under `channel`, `channel.kind` = Online."""
    _channels(clip, lookup=True)
    badge = f".fireflyer-dashboard-cell[data-cid=total] {_BADGE}"
    form = f"{badge} form.fireflyer-filter-add"
    clip.goto(f"/d/_admin/{quote(_DASHBOARD)}")
    clip.hold(1.4)
    _open(clip, badge)
    clip.tap(f"{form} .ff-colpick > summary", settle=0.6)
    clip.tap(f"{form} .ff-colpick-group:has([data-column=channel]) summary.ff-colpick-more", settle=1.0)
    clip.tap(f"{form} .ff-colpick-item[data-column='channel.kind']", settle=0.2)
    clip.page.wait_for_selector(f"{form} input[name=filter_column][value='channel.kind']", state="attached")
    clip.hold(0.6)
    _tick(clip, badge, "Online")
    _add(clip, badge)
    _look(clip, badge, 3.0)


def _orders(clip: Clip, mapping: str | None = None) -> None:
    """The dictionary scenes' data (`_channels`), `orders` mapped by `mapping`
    when given — the next version, built."""
    _channels(clip)
    if mapping is not None:
        clip.page.request.post(f"{clip.base}/datasets/_admin/orders/mapping", form={"mapping": mapping})
        time.sleep(1.5)                                  # the build runs in the background


def dataset_upload(clip: Clip) -> None:
    """docs/use-cases.md → "Upload a dataset": `orders` from the New dataset
    dialog, built; its columns, then the values of `status` and `segment`."""
    page = clip.page
    _channels(clip, seed=False)
    clip.goto("/datasets/_admin")
    clip.hold(1.0)
    _dialog(clip, "th.actions button[title='New dataset']")
    _fast(clip, "orders", 3)
    clip.click("#upload-dialog textarea[name=description]", settle=0.1)
    _fast(clip, "One row per order, the last 70 days")
    clip.move("#upload-dialog input[name=file]")
    page.set_input_files("#upload-dialog input[name=file]", files=[{
        "name": "orders.csv", "mimeType": "text/csv", "buffer": _orders_csv(),
    }])
    clip.hold(0.8)
    clip.click("#upload-dialog button.ok", settle=1.0)
    page.reload()
    _built(clip)
    clip.hold(2.0)                                       # its rows, columns, size, checks
    clip.click(".ds-item[data-key=status]", settle=2.2)  # the values, as bars
    clip.click(".ds-item[data-key=segment]", settle=2.2)  # some rows have no value


def _raw_orders() -> str:
    """The orders' mapping with `gift` and `tags` still text."""
    return ((SEEDS / "orders.mapping.yaml").read_text()
            .replace("to_bool(gift)", "gift").replace("to_list(tags, ;)", "tags"))


def dataset_edit(clip: Clip) -> None:
    """docs/use-cases.md → "Edit columns with UI": `tags` read as a list and
    `gift` as yes / no with Read as, `lat` hidden; saved, built."""
    _orders(clip, _raw_orders())
    clip.goto("/datasets/_admin/orders?column=tags")
    clip.hold(1.4)                                       # text: "new;vip"
    clip.click("#ds-modes button[data-mode=edit]", settle=0.6)
    clip.click(".ds-card .ds-read-as", settle=0.6)
    clip.click(".ds-card .ds-menu .ds-mi:has-text('list')", settle=1.6)   # to_list(tags, ;), checked
    clip.click(".ds-item[data-name=gift]", settle=0.4)
    clip.click(".ds-card .ds-read-as", settle=0.5)
    clip.click(".ds-card .ds-menu .ds-mi:has-text('yes / no')", settle=1.6)
    clip.click(".ds-item[data-name=lat]", settle=0.4)
    clip.click(".ds-card [data-field=tags]", settle=0.6)
    clip.click(".ds-tag-box .ds-mi:has-text('hidden')", settle=1.0)       # a service column
    clip.click("#ds-save", settle=0.2)
    _built(clip)                                         # 1.2
    clip.click(".ds-item[data-key=tags]", settle=2.4)    # a list: its items


def dataset_code(clip: Clip) -> None:
    """docs/use-cases.md → "Edit columns with code": a computed column
    `amount_cents` typed as YAML; saved, built, and its values."""
    page = clip.page
    _orders(clip)
    clip.goto("/datasets/_admin/orders")
    clip.hold(0.8)
    clip.click("#ds-modes button[data-mode=code]", settle=0.8)
    clip.click("#ds-columns .cm-content", settle=0.2)
    page.keyboard.press("ControlOrMeta+End")            # the empty last line
    clip.type("  amount_cents:", per_key=0.05)
    page.keyboard.press("Enter")                         # Enter keeps the key's indent
    clip.type("  formula: to_number(amount) * 100", per_key=0.04)
    clip.hold(1.2)
    clip.click("#ds-save", settle=0.2)
    _built(clip)
    clip.click(".ds-item[data-key=amount_cents]", settle=2.6)


def dataset_compare(clip: Clip) -> None:
    """docs/use-cases.md → "Compare dataset versions": compare mode on the last
    change, a step older, then the version chip's history."""
    mapping = (SEEDS / "orders.mapping.yaml").read_text().replace(
        "  channel: channel", "  channel:\n    formula: channel\n    name: Sales channel")
    _orders(clip, mapping)
    clip.goto("/datasets/_admin/orders")
    clip.hold(0.8)
    clip.click("#ds-modes button[data-mode=compare]", settle=2.4)          # 1.1 → 1.2
    clip.click("button[aria-label='One revision older (both sides)']", settle=2.4)
    clip.click("#ds-history summary", settle=2.6)


def dataset_permissions(clip: Clip) -> None:
    """docs/use-cases.md → "Set dataset permissions": a new role `consumers`
    that reads only the consumer orders; how many rows it sees, saved."""
    _orders(clip)
    clip.page.request.post(f"{clip.base}/access/consumers/delete")
    clip.goto("/datasets/_admin/orders")
    clip.hold(0.8)
    clip.click("#ds-modes button[data-mode=access]", settle=1.0)
    clip.click(".ds-access-add > summary", settle=0.5)
    clip.click(".ds-access-new input", settle=0.2)
    clip.type("consumers", per_key=0.06)
    clip.press("Enter", settle=1.0)                      # a new role, reading all of it
    clip.tap(".ds-access-row[data-role=consumers] .ds-full-chip", settle=0.8)
    draft = ".ds-access-row[data-role=consumers] .ds-draft"
    item = clip.page.locator(f"{draft} .ff-colpick-item[data-column=segment]").first
    item.evaluate("e => e.scrollIntoView({block: 'nearest'})")
    clip.tap(f"{draft} .ff-colpick-item[data-column=segment]", settle=1.0)
    clip.tap(f"{draft} label.ff-filter-choice:has(input[value='consumer'])", settle=0.4)
    clip.tap(f"{draft} .ds-filter-ok", settle=1.6)       # the rows it sees
    clip.click("#ds-save", settle=2.0)


def column_tags(clip: Clip) -> None:
    """docs/use-cases.md → "Find a column": the search; the filter menu's
    dataset order and numbers; in edit mode, the tag `money` on `unit_price`
    and, ⌥↓ later, on `amount`; then the list filtered to it."""
    _orders(clip)
    clip.goto("/datasets/_admin/orders")
    clip.hold(1.2)
    clip.click("#ds-q", settle=0.2)
    clip.type("price", per_key=0.12)
    clip.hold(1.4)                                       # by key or by name
    clip.press("Escape", settle=0.4)
    clip.click("#ds-filter", settle=1.4)                 # the order, the tags, the types
    clip.click(".ds-menu .ds-mi[data-pick='sort:order']", settle=0.6)
    clip.click(".ds-menu .ds-mi[data-pick='kind:number']", settle=0.8)
    clip.press("Escape", settle=1.0)                     # the numbers, in the dataset's order
    clip.click(".ds-item[data-key=unit_price]", settle=0.8)
    clip.press("e", settle=0.6)                          # edit mode, the same column
    clip.click(".ds-card [data-field=tags]", settle=0.3)
    clip.type("money", per_key=0.07)
    clip.press("Enter", settle=0.4)
    clip.press("Alt+ArrowDown", settle=0.8)              # amount, the cursor in Tags
    clip.type("mo", per_key=0.1)
    clip.hold(0.8)                                       # money, from the column before
    clip.tap(".ds-tag-box .ds-mi:has-text('money')", settle=0.6)
    clip.click("#ds-save", settle=0.2)
    _built(clip)                                         # no build: tags only; the filter starts again
    clip.click("#ds-filter", settle=0.6)
    clip.click(".ds-menu .ds-mi[data-pick='tag:money']", settle=0.4)
    clip.press("Escape", settle=2.4)


def column_names(clip: Clip) -> None:
    """docs/use-cases.md → "Name and describe a column": in edit mode, a name
    for `channel` beside its key and a description under its row; saved with no build; then
    the dashboard's table shows the name, and the description on hover."""
    page = clip.page
    _channels(clip)
    clip.goto("/datasets/_admin/orders?column=channel")
    clip.hold(0.8)
    clip.click("#ds-modes button[data-mode=edit]", settle=0.6)
    clip.click(".ds-card [data-field=label]", settle=0.3)
    clip.type("Sales channel", per_key=0.05)
    clip.click(".ds-card [data-field=description]", settle=0.2)
    _fast(clip, "Where the customer placed the order: web, shop or phone.")
    clip.hold(0.6)
    clip.click("#ds-save", settle=0.2)
    _built(clip)                                         # the next version, at once
    clip.hold(1.6)                                       # the name in the list, the key under it
    clip.goto(f"/d/_admin/{quote(_DASHBOARD)}")
    page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(1.0)
    page.locator(".fireflyer-dashboard-cell[data-cid=by_channel]").evaluate("e => e.scrollIntoView({block: 'start'})")
    clip.hold(0.8)
    clip.move(".fireflyer-table th:has-text('Sales channel')")
    clip.hold(3.0)                                       # the name, and what it means


def heat(clip: Clip) -> None:
    """docs/use-cases.md → "Show two dimensions in a heat map": the demo's
    "Revenue by channel over time" — a cell's card on hover, the grain picker
    to weeks, then a click on a cell and on a row's name, which filter the
    rest of the page."""
    page = clip.page
    chart = ".fireflyer-dashboard-cell[data-cid=channel_week]"
    clip.goto("/d/demo/orders-overview#Breakdowns")
    clip.hold(1.0)
    page.locator(chart).evaluate("e => e.scrollIntoView({block: 'start'})")
    clip.hold(1.0)
    cells = f"{chart} .fireflyer-heat-cell:not(.is-empty)"
    for i in (3, 9, 14):
        clip.move(f"{cells} >> nth={i}")
        clip.hold(1.0)                                              # its card
    def settled(seconds: float) -> None:
        """A click redraws the page: wait for it, and keep the chart in view."""
        page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
        page.locator(chart).evaluate("e => e.scrollIntoView({block: 'start'})")
        clip.hold(seconds)

    clip.click(f"{chart} .fireflyer-heat-grain-seg[title=Week]", settle=0.3)
    settled(1.4)
    clip.move(f"{cells} >> nth=6")
    clip.hold(0.8)
    clip.click(f"{cells} >> nth=6", settle=0.3)                     # both dimensions
    settled(2.2)
    clip.click(f"{cells} >> nth=6", settle=0.3)                     # off again
    settled(1.2)
    clip.click(f"{chart} .fireflyer-heat-row >> nth=0", settle=0.3)  # one channel
    settled(2.6)


def group_level(clip: Clip) -> None:
    """docs/use-cases.md → "Group a chart by a dictionary level": in edit mode
    the pie's column becomes `channel.kind` (+ under `channel`), the preview
    and the dashboard show Online and Offline; a click on Online filters the
    table to the online channels. Nothing is saved."""
    page = clip.page
    _channels(clip, lookup=True)
    clip.goto(f"/d/_admin/{quote(_DASHBOARD)}")
    clip.hold(1.6)
    clip.click("#ff-modes button[data-mode=edit]", settle=0.6)
    cell = ".fireflyer-dashboard-cell[data-cid=share]"
    clip.move(cell)
    clip.hold(0.3)
    clip.move(f"{cell} .fireflyer-edit-btn")
    page.locator(f"{cell} .fireflyer-edit-btn").dispatch_event("click")   # the end "+" strip covers it at 540px
    page.wait_for_selector("#ff-modal-form [data-param=column]")
    clip.hold(1.0)
    field = "#ff-modal-form [data-param=column]"
    more = f"{field} .ff-colpick-group:has([data-column=channel]) summary.ff-colpick-more"
    level = f"{field} .ff-colpick-item[data-column='channel.kind']"
    clip.tap(f"{field} .ff-colpick-field", settle=0.6)
    page.locator(more).evaluate("e => e.scrollIntoView({block: 'center'})")    # within the modal
    clip.hold(0.3)
    clip.tap(more, settle=0.8)
    page.locator(level).evaluate("e => e.scrollIntoView({block: 'center'})")
    clip.tap(level, settle=2.0)                                       # the preview
    clip.click("#ff-modal-form button[type=submit]", settle=2.0)
    clip.click("#ff-modes button[data-mode=view]", settle=1.2)
    clip.click(f"{cell} li:has(.label:text-is('Online'))", settle=1.0)   # Online: the table follows
    page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(3.0)


_SALES = "Sales by unit"


# A second office "Mykolaiv", under West — the first (8) is under South: the
# same name, two ids (the same-name scene).
_SAME_NAME_UNITS = b"11,Mykolaiv\n"
_SAME_NAME_SALES = b"1101,11;4;1,Coffee,520\n1102,11;4;1,Tea,140\n"


def _sales(clip: Clip, same_name: bool = False) -> None:
    """Remove the tree scene's data, then make it again: the dictionary
    `units`, `sales` with its tree column `unit` (scenes/sales.mapping.yaml)
    and the dashboard "Sales by unit". `same_name`: with a second office
    "Mykolaiv", under West."""
    req, base = clip.page.request, clip.base
    req.post(f"{base}/d/_admin/{quote(_SALES)}/delete")
    req.post(f"{base}/datasets/_admin/sales/delete")
    req.post(f"{base}/datasets/_admin/units/delete")
    units, sales = (SEEDS / "units.csv").read_bytes(), (SEEDS / "sales.csv").read_bytes()
    if same_name:
        units, sales = units + _SAME_NAME_UNITS, sales + _SAME_NAME_SALES
    _upload(clip, "units", units, "The units of the company", "dictionary")
    _upload(clip, "sales", sales, "One row per sale, with its unit and the units over it")
    req.post(f"{base}/datasets/_admin/sales/mapping", form={"mapping": (SEEDS / "sales.mapping.yaml").read_text()})
    req.post(f"{base}/d/_admin/new", form={"name": _SALES})
    req.post(f"{base}/d/_admin/{quote(_SALES)}/save", form={"yaml_text": (SEEDS / "sales-by-unit.yaml").read_text()})
    time.sleep(1.5)                                      # the builds run in the background


def tree(clip: Clip) -> None:
    """docs/use-cases.md → "Show a tree of units": + opens Company, then
    North; a click on Kyiv, then West, filters the bar to them, and the tree
    stays open."""
    _sales(clip)
    table = ".fireflyer-dashboard-cell[data-cid=tree]"

    def unit(name: str) -> str:
        """The row of unit `name`, whatever its + / −."""
        return f"{table} tr:has(td.fireflyer-table-tree:text-matches('^[+−]?\\s*{name}$'))"

    clip.goto(f"/d/_admin/{quote(_SALES)}")
    clip.hold(2.0)                                       # All, and the company under it
    clip.click(f"{unit('Company')} button.fireflyer-table-toggle", settle=1.6)
    clip.click(f"{unit('North')} button.fireflyer-table-toggle", settle=2.0)
    clip.click(f"{unit('Kyiv')} td.num", settle=1.8)    # the bar: Kyiv; the tree stays open
    clip.click(f"{unit('West')} td.num", settle=3.0)    # the bar: Kyiv and West


def filter_tree(clip: Clip) -> None:
    """docs/use-cases.md → "Filter a tree": the revenue badge, `unit` = South
    (the units in the data), + on South, then ≠ South."""
    _sales(clip)
    badge = f".fireflyer-dashboard-cell[data-cid=total] {_BADGE}"
    table = ".fireflyer-dashboard-cell[data-cid=tree]"
    clip.goto(f"/d/_admin/{quote(_SALES)}")
    clip.hold(1.4)
    _open(clip, badge)
    _column(clip, badge, "unit")
    clip.hold(1.0)                                       # the units of the data, by name
    clip.tap(f"{badge} form.fireflyer-filter-add input[placeholder='Search values']", settle=0.2)
    clip.type("sou")
    clip.hold(0.8)
    _tick(clip, badge, "3")                              # South
    _add(clip, badge)
    _look(clip, badge, 2.4)                              # the table and the bar start at South
    clip.click(f"{table} tr:has(td.fireflyer-table-tree:text-matches('^[+−]?\\s*South$')) "
               "button.fireflyer-table-toggle", settle=2.2)
    _edit_to_not_in(clip, badge)                         # every unit but South


def same_name(clip: Clip) -> None:
    """docs/use-cases.md → "Show two items with one name": West and South
    each have an office "Mykolaiv". The tree shows both; a click on each
    filters the bar to two bars "Mykolaiv", and each tooltip shows its id."""
    _sales(clip, same_name=True)
    table = ".fireflyer-dashboard-cell[data-cid=tree]"
    bars = ".fireflyer-dashboard-cell[data-cid=by_unit] svg rect[data-i"

    def unit(name: str) -> str:
        return f"{table} tr:has(td.fireflyer-table-tree:text-matches('^[+−]?\\s*{name}$'))"

    clip.goto(f"/d/_admin/{quote(_SALES)}")
    clip.hold(1.4)
    clip.click(f"{unit('Company')} button.fireflyer-table-toggle", settle=1.2)
    clip.click(f"{unit('West')} button.fireflyer-table-toggle", settle=1.2)
    clip.click(f"{unit('South')} button.fireflyer-table-toggle", settle=1.8)   # two "Mykolaiv"
    clip.click(f"{unit('Mykolaiv')} >> nth=0", settle=1.4)  # the bar: one Mykolaiv
    clip.click(f"{unit('Mykolaiv')} >> nth=1", settle=1.6)  # and the other
    clip.move(f'{bars}="0"]')
    clip.hold(2.0)                                          # one id in the tooltip
    clip.move(f'{bars}="1"]')
    clip.hold(2.6)                                          # the other


def full_screen(clip: Clip) -> None:
    """docs/use-cases.md → "Look at a chart in full screen" (local paths mode,
    the `demo` path's "Orders overview"): "Sessions by channel" in full screen,
    2 bars a page and the pager, Esc; then "All orders" with 20 rows a page.
    Nothing is saved, so the file in git is untouched."""
    page = clip.page
    full = ".fireflyer-dashboard-cell.is-full"
    def settled(seconds: float) -> None:
        page.wait_for_selector(".htmx-request", state="detached", timeout=15000)
        clip.hold(seconds)

    def page_size(rows: str) -> None:
        field = f"{full} input.fireflyer-per-page"
        clip.click(field, settle=0.2)
        page.locator(field).fill("")                                  # no `change` yet
        clip.type(rows, per_key=0.15)
        clip.press("Enter", settle=0.2)
        settled(1.4)

    clip.goto("/d/demo/orders-overview#Breakdowns")
    cell = ".fireflyer-dashboard-cell[data-cid=sessions]"
    page.locator(cell).evaluate("e => e.scrollIntoView({block: 'center'})")
    clip.hold(1.0)
    clip.move(cell)
    clip.hold(0.6)                                                    # its button shows
    clip.click(f"{cell} > .fireflyer-full-btn", settle=0.2)
    settled(1.4)
    page_size("2")                                                    # the pager shows
    step = f'{full} button[aria-label="Next page"]:not([disabled])'
    for _ in range(2):                                                # to the last page
        if not page.locator(step).count():
            break
        clip.click(step, settle=0.2)
        settled(1.2)
    clip.press("Escape", settle=0.2)
    settled(1.2)

    clip.click(".fireflyer-tab >> text=Orders", settle=0.2)
    page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(0.8)
    cell = ".fireflyer-dashboard-cell[data-cid=all_orders]"
    clip.move(cell)
    clip.hold(0.4)
    clip.click(f"{cell} > .fireflyer-full-btn", settle=0.2)
    settled(1.4)
    page_size("20")
    clip.hold(1.0)
    clip.click(f"{full} > .fireflyer-full-btn", settle=0.2)           # closed: 8 rows again
    settled(1.6)


def switch(clip: Clip) -> None:
    """docs/use-cases.md → "Switch between charts" (local paths mode, the `demo`
    path's "Orders overview", its Breakdowns tab): the switch's tabs, a click
    on the pie that colours its tab once another tab is open, then in edit mode
    a new tab and a chart moved into it, and the YAML. Nothing is saved, so the
    file in git is untouched."""
    page = clip.page
    clip.goto("/d/demo/orders-overview#Breakdowns")
    clip.hold(1.0)
    clip.click(".fireflyer-switch-tab[data-tab-name=Statuses]", settle=1.2)
    clip.click(".fireflyer-switch-tab[data-tab-name=Channels]", settle=1.0)
    clip.click(".fireflyer-pie path[data-i='1']", settle=1.4)         # a cross-filter
    clip.click(".fireflyer-switch-tab[data-tab-name=Statuses]", settle=1.6)  # Channels is coloured

    clip.click("#ff-modes button[data-mode=edit]", settle=0.4)
    clip.click(".fireflyer-switch-add", settle=0.6)                   # a new tab, named at once
    clip.type("Traffic")
    clip.press("Enter", settle=1.0)
    cell = ".fireflyer-dashboard-cell[data-cid=sessions]"
    page.evaluate("document.querySelector('.pane-body').scrollTo({top: 400, behavior: 'smooth'})")
    clip.hold(0.6)                                                    # down to the sessions chart
    clip.move(cell)
    clip.hold(0.2)
    clip.move(f"{cell} .fireflyer-move-btn")
    page.mouse.click(*clip.at)
    clip.hold(0.4)
    page.evaluate("document.querySelector('.pane-body').scrollTo({top: 0, behavior: 'smooth'})")
    clip.hold(0.6)                                                    # up to the tabs
    clip.tap(".fireflyer-switch-tab[data-tab-name=Traffic]", settle=1.0)   # the move stays
    clip.click(".fireflyer-switch-body .fireflyer-add-row >> visible=true", settle=1.6)
    clip.click("#ff-modes button[data-mode=code]", settle=0.4)
    page.evaluate("""() => {
        const view = document.getElementById('code').cmView;
        const at = view.state.doc.toString().indexOf('  Breakdowns:');
        view.scrollDOM.scrollTop = view.lineBlockAt(at).top - 8;
    }""")
    clip.hold(2.6)


_STAYS = "Hotel stays"
_STAYS_TABLE = f".fireflyer-dashboard-cell[data-cid=stays] {_BADGE}"


_HOTEL_TIME = "Hotel time"


def _stays(clip: Clip, dashboard: str = _STAYS, seed: str = "hotel-stays.yaml") -> None:
    """Remove the period scenes' data, then make it again: `stays`, whose
    `stay` is a period of its service columns `check_in` and `check_out`
    (scenes/stays.mapping.yaml), and the `dashboard` of `seed`."""
    req, base = clip.page.request, clip.base
    for name in (_STAYS, _HOTEL_TIME):
        req.post(f"{base}/d/_admin/{quote(name)}/delete")
    req.post(f"{base}/datasets/_admin/stays/delete")
    _upload(clip, "stays", (SEEDS / "stays.csv").read_bytes(), "One row per stay in the hotel, December 2026")
    req.post(f"{base}/datasets/_admin/stays/mapping", form={"mapping": (SEEDS / "stays.mapping.yaml").read_text()})
    req.post(f"{base}/d/_admin/new", form={"name": dashboard})
    req.post(f"{base}/d/_admin/{quote(dashboard)}/save", form={"yaml_text": (SEEDS / seed).read_text()})
    time.sleep(1.5)                                      # the build runs in the background


def period(clip: Clip) -> None:
    """docs/use-cases.md → "Filter on a period": the dataset's page shows
    `stay`, a period of two hidden columns; on the dashboard, a filter on it
    from the 10th to the 12th keeps every stay that overlaps those days."""
    page = clip.page
    _stays(clip)
    clip.goto("/datasets/_admin/stays")
    clip.hold(1.0)
    clip.click(".ds-item[data-key=stay]", settle=2.4)  # the period, its parts hidden
    clip.goto(f"/d/_admin/{quote(_STAYS)}")
    page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(1.6)
    _open(clip, _STAYS_TABLE, settle=0.8)
    _column(clip, _STAYS_TABLE, "stay")
    form = f"{_STAYS_TABLE} form.fireflyer-filter-add"
    clip.tap(f"{form} .ff-range-label", settle=1.2)       # the date picker
    clip.tap(f"{form} .ff-cal-month[data-side=left] .ff-cal-day >> text='10'", settle=0.8)
    clip.tap(f"{form} .ff-cal-month[data-side=right] .ff-cal-nav[aria-label='Previous month']", settle=0.6)
    clip.tap(f"{form} .ff-cal-month[data-side=right] .ff-cal-day >> text='12'", settle=1.2)
    _add(clip, _STAYS_TABLE)
    _look(clip, _STAYS_TABLE, 4.0)                        # every stay those days touch


def filter_value(clip: Clip) -> None:
    """docs/use-cases.md → "Count the time inside the dates": the dashboard
    opens on the 10th to the 12th — the time each stay was in the hotel in
    those days, not its whole length; the range changed to the 14th to the
    18th, every chart follows."""
    page = clip.page
    badge = f".fireflyer-dashboard-cell[data-cid=total] {_BADGE}"
    form = f"{badge} form.fireflyer-filter-add"
    _stays(clip, _HOTEL_TIME, "hotel-time.yaml")
    clip.goto(f"/d/_admin/{quote(_HOTEL_TIME)}")
    page.wait_for_selector(".fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(2.0)
    clip.move(".fireflyer-dashboard-cell[data-cid=stays] th:has-text('In the dates')")
    clip.hold(2.4)                                       # each stay's part inside the dates
    _open(clip, badge, settle=1.0)
    clip.tap(f"{badge} .fireflyer-filter-table tr.is-editable:has-text('Stay') .vals", settle=1.4)
    clip.tap(f"{form} .ff-cal-month[data-side=left] .ff-cal-day >> text='14'", settle=0.8)
    clip.tap(f"{form} .ff-cal-month[data-side=right] .ff-cal-day >> text='18'", settle=1.2)
    _add(clip, badge)
    _look(clip, badge, 4.0)                              # every chart, the new dates


def _answered(n: int) -> str:
    """The thread's `n`th answer is there, its cards drawn."""
    return (f"#dx-thread > .dx-msg.is-bot:not(:has(.ds-spin)) >> nth={n - 1}")


def explore(clip: Clip) -> None:
    """docs/use-cases.md → "Explore a dataset": explore mode and its first
    questions; two columns into a question; the answer, a live chart, and its
    YAML; a second question; a click on a week filters both cards. It asks
    the live assistant: the portal needs its key."""
    page = clip.page
    _orders(clip)
    clip.goto("/datasets/_admin/orders")
    page.evaluate("localStorage.removeItem('ff-explore:_admin/orders')")
    page.evaluate("history.replaceState(null, '', location.pathname)")      # no `f` from before
    clip.hold(0.8)
    clip.click("#ds-modes [data-mode=explore]", settle=1.6)   # the first questions, from the columns
    clip.click(".ds-item[data-key=amount]", settle=0.3)
    clip.click(".ds-item[data-key=channel]", settle=0.5)
    clip.click("#dx-q", settle=0.2)
    clip.type("Revenue by channel", per_key=0.06)
    clip.press("Enter", settle=0.1)
    clip.wait_for(_answered(1))
    page.wait_for_selector("#dx .fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(2.2)                                       # a live card
    clip.click(".dx-seg [data-view=code]", settle=2.4)   # its YAML
    clip.click(".dx-seg [data-view=chart]", settle=0.6)
    clip.click("#dx-q", settle=0.2)
    clip.type("Orders by week", per_key=0.06)
    clip.press("Enter", settle=0.1)
    clip.wait_for(_answered(2))
    page.wait_for_selector("#dx .fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(1.6)
    clip.tap("#dx .fireflyer-dashboard-row >> nth=1 >> rect[hx-post] >> nth=2", settle=0.2)
    page.wait_for_selector("#dx .fireflyer-cell-loading", state="detached", timeout=15000)
    clip.hold(1.2)
    # Up to the first card, under the top bar: that week only.
    rise = page.evaluate("document.querySelector('#dx .fireflyer-dashboard-row').getBoundingClientRect().top - 70")
    for _ in range(8):
        page.mouse.wheel(0, rise / 8)
        clip.hold(0.06)
    clip.hold(2.8)


SCENES = {
    "users-roles": users_roles, "sso": sso, "groups": groups, "edit-chart": edit_chart,
    "filter-text": filter_text, "filter-number": filter_number, "filter-date": filter_date,
    "filter-default": filter_default,
    "filter-yes-no": filter_yes_no, "filter-list": filter_list,
    "dataset-query": dataset_query, "usage": usage,
    "dictionary-create": dictionary_create, "dictionary-lookup": dictionary_lookup,
    "filter-level": filter_level, "group-level": group_level, "heat": heat, "tree": tree, "filter-tree": filter_tree,
    "same-name": same_name, "switch": switch, "full-screen": full_screen, "column-names": column_names, "period": period,
    "filter-value": filter_value, "dataset-upload": dataset_upload, "dataset-edit": dataset_edit,
    "dataset-code": dataset_code, "dataset-compare": dataset_compare, "dataset-permissions": dataset_permissions,
    "column-tags": column_tags, "explore": explore,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("scene", choices=sorted(SCENES))
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--host-rules", default="",
                        help="Chromium's host resolver rules, e.g. \"MAP keycloak 127.0.0.1\" (the sso scene)")
    args = parser.parse_args()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=[f"--host-resolver-rules={args.host_rules}"] if args.host_rules else [])
        # The portal's own certificate is self-signed.
        page = browser.new_page(viewport=SIZE, color_scheme="dark", ignore_https_errors=True)
        page.add_init_script(_CURSOR)
        clip = Clip(page, args.base)
        _login(clip)
        SCENES[args.scene](clip)
        out = MEDIA / f"{args.scene}.webp"
        size = clip.save(out)
        browser.close()
    print(f"{out} — {len(clip.frames)} frames, {size // 1024} KB")


if __name__ == "__main__":
    main()
