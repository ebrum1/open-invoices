#!/usr/bin/env python3
"""
Read the list of open charges from OpenVPMS: Reporting > Work In Progress.

It signs in, opens the list, reads every page and signs out.  It only looks: it opens no invoice and presses nothing that
saves, prints or sends.  Written against OpenVPMS 2.1.1.

Two traps in that screen, and what the reader does about them:
  * The list opens sorted by client only.  Invoices of the same client then have no fixed order, so one can be shown on two
    pages and another on none.  The reader sorts by Date first, which OpenVPMS completes with the record number.
  * The list opens for one location.  An invoice without a location would be missed, so the reader sets every filter to All.
Reception works while this runs, so a list can change between two pages.  The reader accepts a list only when two full
passes in a row agree, with full pages and dates in order.

Environment: OPENVPMS_URL (http(s)://host:port/openvpms), OPENVPMS_USER, OPENVPMS_PASSWORD.
"""
from __future__ import annotations

import os
import re
import time
from datetime import date, datetime

COLUMNS = ["Type", "Customer", "Status", "Date", "Amount"]
DATE_FORMAT = "%d/%m/%Y"
STEP_SECONDS = 45

# What the page shows, as plain data.  Runs in the page and changes nothing.
STATE_JS = r"""
(want) => {
  const clean = (s) => s.replace(/\s+/g, " ").trim();
  const shown = (e) => e.getClientRects().length > 0;
  const holder = (e) => { const h = e && e.closest("div[id]"); return h ? h.id : null; };
  const lists = [...document.querySelectorAll("table")].filter((t) => shown(t) && t.rows.length
    && [...t.rows[0].cells].map((c) => clean(c.textContent)).join("|") === want);
  const list = lists.length === 1 ? lists[0] : null;
  const heads = list ? [...list.rows[0].cells] : [];
  const selects = [...document.querySelectorAll("select")].filter(shown);
  const pager = selects.find((s) => s.options.length && [...s.options].every((o, i) => o.text.trim() === String(i + 1)));
  const arrow = (name) => holder([...document.querySelectorAll('img[src*="navigation/' + name + '"]')].find(shown));
  const dateHead = heads.find((c) => clean(c.textContent) === "Date");
  return {
    title: [...document.querySelectorAll("span")].some((e) => clean(e.textContent) === "Reporting - Work In Progress"),
    lists: lists.length,
    empty: !lists.length && /No results to display/i.test(document.body.innerText),
    sorted: heads.filter((c) => c.querySelector('img[id$="_icon"]')).map((c) => clean(c.textContent)).join(),
    page: pager ? pager.selectedIndex + 1 : 1,
    pages: pager ? pager.options.length : 1,
    filters: selects.filter((s) => s.options[0].text.trim() === "All" && s.selectedIndex !== 0).map((s) => s.id),
    // The From and To dates can be typed into only while "All" is off.  Their format varies ("30/12/2026", "Dec 30, 2026").
    limitedDates: [...document.querySelectorAll('input[type="text"]')].filter((i) => shown(i) && !i.readOnly && !i.disabled
      && /\d.*\b\d{4}\b/.test(i.value)).length > 0,
    dateHead: dateHead ? (dateHead.querySelector("[id]") || dateHead).id : null,
    next: arrow("next"), first: arrow("first"),
    rows: list ? [...list.rows].slice(1).map((r) => [...r.cells].map((c) => clean(c.textContent))) : [],
  };
}
"""


class ReadError(Exception):
    """Something the owner can act on.  Never carries an address, a name or a figure: the run log may be public."""


# --------------------------------------------------------------------------- what happened, for the log

class Trace:
    """The conversation with the server, told so that it can stand in a public log: the kind of each request, the answer
    and the seconds.  Never an address, a user name, a page title or anything a page says."""

    def __init__(self, page):
        self.start, self.lines, self.waiting = time.monotonic(), [], {}
        page.on("request", lambda r: self.waiting.__setitem__(r, self.at()))
        page.on("response", lambda r: self.note(r.request, str(r.status)))
        page.on("requestfailed", lambda r: self.note(r, "failed " + re.sub(r"[^A-Z_]", "", (r.failure or "").split("net::")[-1])))
        page.on("dialog", self.dialog)

    def at(self) -> float:
        return time.monotonic() - self.start

    @staticmethod
    def kind(request) -> str:
        path, _, query = request.url.partition("?")
        service = re.search(r"serviceId=([\w.]+)", query)
        last = re.sub(r"\d+", "N", path.rstrip("/").rsplit("/", 1)[-1])
        return f"{request.method} {last}{' ' + service.group(1) if service else ''}{' status=error' if 'status=error' in query else ''}"

    def note(self, request, result: str) -> None:
        begun = self.waiting.pop(request, None)
        self.lines.append(f"{self.at():6.1f} s  {self.kind(request)} -> {result}" + (f"  ({self.at() - begun:.1f} s)" if begun is not None else ""))

    def dialog(self, d) -> None:
        code = re.search(r"HTTP Status (\d+)", d.message)
        self.lines.append(f"{self.at():6.1f} s  the page showed a message{' about HTTP ' + code.group(1) if code else ''}")
        d.dismiss()

    def tell(self, page) -> None:
        print("What happened, without addresses or names:", flush=True)
        for line in self.lines[-60:]:
            print("  " + line, flush=True)
        for request, begun in list(self.waiting.items())[-10:]:
            print(f"  still waiting after {self.at() - begun:.0f} s: {self.kind(request)}", flush=True)
        try:
            print("  the page now: " + page.evaluate("""() => `${document.readyState}, ${document.body ? document.body.innerText.trim().length : 0} characters, `
              + `sign-in form ${document.querySelector('input[name="password"]') ? 'present' : 'absent'}, last part of the address: `
              + location.pathname.split('/').pop().replace(/\\d+/g, 'N')"""), flush=True)
        except Exception:
            print("  the page now: no answer", flush=True)


# --------------------------------------------------------------------------- from text to values

def parse_day(text: str) -> date:
    try:
        return datetime.strptime(text, DATE_FORMAT).date()
    except ValueError:
        raise ReadError("A date in the list is not day/month/year, so the date format of OpenVPMS may have changed.") from None


def parse_amount(text: str) -> float:
    s = text.strip()
    negative = s.startswith("(") or "-" in s
    digits = re.sub(r"[^\d.,]", "", s).replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?", digits):
        raise ReadError("An amount in the list could not be read.")
    return -float(digits) if negative else float(digits)


def to_row(cells: list[str]) -> dict:
    if len(cells) != len(COLUMNS):
        raise ReadError("A line of the list does not have the five expected columns.")
    kind, customer, status, day, amount = cells
    return {"type": kind, "customer": customer, "status": status, "day": parse_day(day), "amount": parse_amount(amount)}


# --------------------------------------------------------------------------- moving through the screens

def state_of(page) -> dict:
    return page.evaluate(STATE_JS, "|".join(COLUMNS))


def settle(page, ready, what: str) -> dict:
    """Wait until the page shows what was asked for, twice in a row, and return it."""
    deadline, last = time.monotonic() + STEP_SECONDS, None
    while time.monotonic() < deadline:
        now = state_of(page)
        if ready(now):
            if now == last:
                return now
            last = now
        else:
            last = None
        page.wait_for_timeout(200)
    raise ReadError(f"OpenVPMS did not show {what} in time.")


def press(page, element_id: str | None, what: str) -> None:
    if not element_id:
        raise ReadError(f"The control for {what} was not found, so the screen may have changed.")
    page.locator(f'[id="{element_id}"]').click()


def sign_in(page, base: str, user: str, password: str) -> None:
    """A sign-in replaces the session.  Anything of the login page that is still loading at that moment carries the old
    session, and OpenVPMS answers it by throwing the new one away.  So the page must be complete before the form goes off,
    and a return to the login page is worth another try."""
    refused = []                                 # OpenVPMS answers 403 when the account may not even start the program
    page.on("response", lambda r: refused.append(r.status) if r.status == 403 and "Echo.Synchronize" in r.url else None)
    for _ in range(3):
        page.goto(f"{base}/login", wait_until="networkidle")
        page.fill('input[name="username"]', user)
        page.fill('input[name="password"]', password)
        page.evaluate("() => { window.beforeSignIn = true; }")
        page.click('input[type="submit"]')
        try:
            page.wait_for_function("""() => location.search.includes('status=error') || /Logout/.test(document.body?.innerText || '')
                || (!window.beforeSignIn && document.readyState === 'complete' && !!document.querySelector('input[name="password"]'))""",
                                   timeout=STEP_SECONDS * 1000)
        except Exception:
            raise ReadError("The sign-in was accepted, but the account lacks a right OpenVPMS needs to start.  See Setup in the README."
                            if refused else "OpenVPMS did not open after the sign-in.") from None
        if "status=error" in page.url:
            raise ReadError("OpenVPMS refused the sign-in.  Check the secrets OPENVPMS_USER and OPENVPMS_PASSWORD.")
        if page.query_selector('input[name="password"]') is None:
            return
    raise ReadError("OpenVPMS accepted the sign-in but went back to its login page, three times.")


def open_list(page) -> None:
    for name in ("Reporting", "Work In Progress"):
        try:
            page.get_by_text(name, exact=True).first.click(timeout=STEP_SECONDS * 1000)
        except Exception:
            raise ReadError(f"'{name}' is not in the menu.  The account may not be allowed to see it.") from None
    now = settle(page, lambda s: s["title"] and (s["lists"] == 1 or s["empty"]), "the Work In Progress list")
    for _ in range(4):
        if not now["filters"]:
            break
        chosen = now["filters"][0]
        page.locator(f'[id="{chosen}"]').select_option(label="All")
        now = settle(page, lambda s: chosen not in s["filters"] and (s["lists"] == 1 or s["empty"]), "the list for all locations")
        page.wait_for_timeout(1500)              # the list is fetched again after the filter changes
        now = settle(page, lambda s: s["lists"] == 1 or s["empty"], "the list for all locations")
    if now["filters"] or now["limitedDates"]:
        raise ReadError("The filters could not all be set to 'All', so the list would be incomplete.")
    if not now["empty"] and now["sorted"] != "Date":
        press(page, now["dateHead"], "sorting by date")
        settle(page, lambda s: s["sorted"] == "Date", "the list sorted by date")


def one_pass(page) -> list[list[str]] | None:
    """Every line of the list, from page 1 to the last; None if the list changed on the way."""
    now = settle(page, lambda s: s["lists"] == 1 or s["empty"], "the list")
    if now["empty"]:
        return []
    if now["page"] != 1:
        press(page, now["first"], "the first page")
        now = settle(page, lambda s: s["page"] == 1, "the first page")
    pages, size, rows = now["pages"], len(now["rows"]), list(now["rows"])
    for n in range(2, pages + 1):
        press(page, now["next"], "the next page")
        now = settle(page, lambda s: s["page"] == n or s["pages"] != pages, "the next page")
        if now["pages"] != pages or (n < pages and len(now["rows"]) != size):
            return None
        rows += now["rows"]
    days = [parse_day(r[3]) for r in rows]
    return rows if days in (sorted(days), sorted(days, reverse=True)) else None


def read_list(page) -> list[list[str]]:
    before = None
    for _ in range(6):
        rows = one_pass(page)
        if rows is not None and rows == before:
            return rows
        before = rows
    raise ReadError("The list kept changing while it was being read.")


def read_open_charges() -> list[dict]:
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    env = {k: os.environ.get(k, "").strip() for k in ("OPENVPMS_URL", "OPENVPMS_USER", "OPENVPMS_PASSWORD")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        raise ReadError(f"Not set: {', '.join(missing)} (Settings > Secrets and variables > Actions).")
    base = re.sub(r"/(login|app(/\d+)?)?/*$", "", env["OPENVPMS_URL"].partition("?")[0])
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL") or None, headless=True)
        try:
            page = browser.new_context(viewport={"width": 1400, "height": 1000}, locale="en-US", timezone_id="Asia/Dhaka").new_page()
            page.set_default_timeout(STEP_SECONDS * 1000)
            trace = Trace(page)
            try:
                sign_in(page, base, env["OPENVPMS_USER"], env["OPENVPMS_PASSWORD"])
                open_list(page)
                return [to_row(r) for r in read_list(page)]
            except ReadError:
                trace.tell(page)
                raise
            except PlaywrightError as e:
                trace.tell(page)
                kind = "could not be reached" if "net::" in str(e).splitlines()[0] else "did not answer as expected"
                raise ReadError(f"OpenVPMS {kind}.") from None
            finally:
                try:
                    page.goto(f"{base}/logout", wait_until="commit", timeout=15000)
                except PlaywrightError:
                    pass                         # the server ends an idle session by itself
        finally:
            browser.close()
