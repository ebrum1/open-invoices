#!/usr/bin/env python3
"""
Count the invoices that are not finalized, carry the trend forward and write one encrypted file for the page.

What it does
  1. Gets the list of open charges from the practice system (scripts/reader.py), or from a test file.
  2. Counts the invoices by status and by age, and adds up what has been charged on them so far.
  3. Reads the file it published last time, compares the two lists, and adds today's figures to the daily trend.
  4. Writes counts and totals only, encrypted with the dashboard password (AES-256-GCM, key from PBKDF2-SHA256 over
     200 000 rounds, the scheme of the two earlier dashboards), to site/data/status.json.enc.

No client name leaves this script.  To tell which invoices are new and which have gone since the last reading, it keeps
a keyed fingerprint of each one (HMAC-SHA256, cut to 16 characters) inside the encrypted file.

Usage
  python3 scripts/update.py                                             # live, as the workflow runs it
  python3 scripts/update.py --rows tests/rows.json --password test      # from a test file

Environment (live): DASHBOARD_PASSWORD, and the variables scripts/reader.py needs.  Optional: PREVIOUS_URL (address of
the published file), DASHBOARD_PASSWORD_PREVIOUS (for one run after the password has changed), START_NEW_HISTORY=true, ACCEPT_EMPTY=true, CLINIC_NAME.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"
MAGIC = b"OPINV1"
PBKDF2_ROUNDS = 200_000
SCHEMA = 1
INVOICE = "invoice"
STATUSES = ["In Progress", "On Hold", "Completed"]


# --------------------------------------------------------------------------- logging
# The run log may be public, so it never carries a figure, a name or an address.

def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"::warning::{msg}" if IN_ACTIONS else f"WARNING: {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"::error::{msg}" if IN_ACTIONS else f"ERROR: {msg}", flush=True)
    sys.exit(1)


# --------------------------------------------------------------------------- encryption

def encrypt(plaintext: bytes, password: str) -> bytes:
    """OPINV1 | salt 16 | nonce 12 | AES-256-GCM ciphertext.  A fresh random salt and nonce for every file."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS, 32)
    return MAGIC + salt + nonce + AESGCM(key).encrypt(nonce, plaintext, None)


def decrypt(blob: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if blob[:6] != MAGIC:
        raise ValueError("not a dashboard data file")
    salt, nonce, ct = blob[6:22], blob[22:34], blob[34:]
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS, 32)
    return AESGCM(key).decrypt(nonce, ct, None)


# --------------------------------------------------------------------------- counting

def is_invoice(row: dict) -> bool:
    return INVOICE in row["type"].lower()


def band_of(age: int, bands: list[dict]) -> str:
    for b in bands:
        if age >= b["from"] and (b["to"] is None or age <= b["to"]):
            return b["key"]
    return bands[0]["key"]                       # a date in the future: counted as opened today


def cell() -> dict:
    return {"n": 0, "value": 0.0}


def tally(rows: list[dict], today: date, cfg: dict) -> dict:
    """The current picture.  Each row: type, customer, status, day (date), amount."""
    bands, old_after = cfg["age_bands"], cfg["old_after_days"]
    out = {
        "open": 0, "value": 0.0, "old": 0, "old_value": 0.0, "oldest": None, "future_dated": 0,
        "by_status": {}, "by_band": {b["key"]: cell() for b in bands},
        "band_status": {b["key"]: {} for b in bands}, "old_by_status": {}, "other_open": {},
    }
    invoices = [r for r in rows if is_invoice(r)]
    for r in rows:
        if not is_invoice(r):
            out["other_open"][r["type"]] = out["other_open"].get(r["type"], 0) + 1
    for r in invoices:
        age = (today - r["day"]).days
        band, value, status = band_of(age, bands), float(r["amount"]), r["status"]
        out["open"] += 1
        out["value"] += value
        for box in (out["by_status"].setdefault(status, cell()), out["by_band"][band]):
            box["n"] += 1
            box["value"] += value
        out["band_status"][band][status] = out["band_status"][band].get(status, 0) + 1
        if age > old_after:
            out["old"] += 1
            out["old_value"] += value
            out["old_by_status"][status] = out["old_by_status"].get(status, 0) + 1
        if age < 0:
            out["future_dated"] += 1
        if out["oldest"] is None or r["day"].isoformat() < out["oldest"]:
            out["oldest"] = r["day"].isoformat()
    for box in [out, *out["by_status"].values(), *out["by_band"].values()]:
        box["value"] = round(box["value"], 2)
    out["old_value"] = round(out["old_value"], 2)

    # Per client, without saying who: how many clients, and how much of the amount the largest few hold.
    per_client: dict[str, list[float]] = {}
    for r in invoices:
        per_client.setdefault(client_key(r), []).append(float(r["amount"]))
    sums = sorted((sum(v) for v in per_client.values()), reverse=True)
    out["clients"] = {"n": len(sums), "most": max(map(len, per_client.values()), default=0), "top5_value": round(sum(sums[:5]), 2)}
    # The list itself carries date, amount and status only: enough to find an invoice in OpenVPMS, not to name a client.
    out["list"] = sorted([r["day"].isoformat(), round(float(r["amount"]), 2), r["status"]] for r in invoices)
    return out


def client_key(row: dict) -> str:
    return " ".join(row["customer"].split()).lower()


def fingerprints(rows: list[dict], secret: str) -> Counter:
    """One keyed fingerprint per open invoice, from client and date; two on one day for one client count twice."""
    key = hashlib.sha256(b"open-invoices-fingerprint" + secret.encode("utf-8")).digest()
    c = Counter()
    for r in rows:
        if is_invoice(r):
            msg = f"{client_key(r)}|{r['day'].isoformat()}".encode("utf-8")
            c[hmac.new(key, msg, hashlib.sha256).hexdigest()[:16]] += 1
    return c


def advance(previous: dict | None, now_counts: dict, prints: Counter, moment: datetime, cfg: dict) -> dict:
    """Yesterday's file plus this reading.  The last reading of a day stands as that day's closing figure."""
    tz = timezone(timedelta(hours=cfg["timezone_offset_hours"]))
    today = moment.astimezone(tz).date().isoformat()
    daily = [dict(d) for d in (previous or {}).get("daily", [])]
    if not daily or daily[-1]["day"] != today:
        daily.append({"day": today, "opened": 0, "cleared": 0})
    d = daily[-1]
    if previous:
        before = Counter(previous.get("prints", {}))
        d["opened"] += sum((prints - before).values())
        d["cleared"] += sum((before - prints).values())
    else:
        d["first"] = True                        # nothing to compare with yet, so no opened or cleared figure
    d.update(open=now_counts["open"], old=now_counts["old"], value=now_counts["value"])
    return {
        "schema": SCHEMA,
        "generated_at": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "today": today,
        "since": (previous or {}).get("since") or today,
        "settings": {k: cfg.get(k) for k in ("timezone_offset_hours", "timezone_name", "title", "clinic", "currency",
                                             "old_after_days", "age_bands")},
        "statuses": STATUSES + sorted(s for s in now_counts["by_status"] if s not in STATUSES),
        "now": now_counts,
        "daily": daily[-cfg["keep_days"]:],
        "prints": dict(prints),
    }


# --------------------------------------------------------------------------- the file published last time

def fetch_previous(url: str, tries: int = 4) -> bytes | None:
    """None only when nothing has been published yet (404).  Any other trouble stops the run, so the trend is never
    lost to a passing fault: the page keeps what it has until the next run."""
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(f"{url}?t={int(time.time())}", headers={"Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = type(e).__name__
        if attempt < tries:
            time.sleep(5 * attempt)
    fail(f"The file published last time could not be read ({err}).  The page stays as it is; the next run tries again.")


def open_previous(blob: bytes | None, password: str) -> dict | None:
    if blob is None:
        return None
    for pw in (password, os.environ.get("DASHBOARD_PASSWORD_PREVIOUS", "")):
        if pw:
            try:
                return json.loads(decrypt(blob, pw))
            except Exception:
                continue
    if os.environ.get("START_NEW_HISTORY", "").lower() == "true":
        warn("The earlier file does not open with this password.  Starting a new history, as asked.")
        return None
    fail("The earlier file does not open with DASHBOARD_PASSWORD.  If you changed the password, put the old one in the "
         "secret DASHBOARD_PASSWORD_PREVIOUS for one run to carry the trend over, or run the workflow by hand with "
         "'Start a new history' ticked.")


# --------------------------------------------------------------------------- main

def load_rows(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)
    for r in rows:
        r["day"] = date.fromisoformat(r["day"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "site", "data", "status.json.enc"))
    ap.add_argument("--rows", help="testing: read the open charges from this JSON file")
    ap.add_argument("--previous", help="testing: the earlier encrypted file on disk")
    ap.add_argument("--password", help="testing: the password (the workflow uses DASHBOARD_PASSWORD)")
    ap.add_argument("--now", help="testing: the moment of the reading (ISO, with offset)")
    args = ap.parse_args()

    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["clinic"] = os.environ.get("CLINIC_NAME", "").strip()      # kept out of the public code, shown after the password
    password = args.password if args.password is not None else os.environ.get("DASHBOARD_PASSWORD", "")
    if not password:
        fail("DASHBOARD_PASSWORD is not set (Settings > Secrets and variables > Actions).  Nothing is published without it.")
    if len(password) < 14:
        warn("DASHBOARD_PASSWORD is short.  Anyone can download the encrypted file and try passwords against it at "
             "leisure; use four or five random words.")

    if args.rows:
        rows = load_rows(args.rows)
    else:
        from reader import ReadError, read_open_charges
        try:
            rows = read_open_charges()
        except ReadError as e:
            fail(f"{e}  The page stays as it is; the next run tries again.")

    moment = datetime.fromisoformat(args.now) if args.now else datetime.now(timezone.utc)
    tz = timezone(timedelta(hours=cfg["timezone_offset_hours"]))
    counts = tally(rows, moment.astimezone(tz).date(), cfg)
    if counts["future_dated"]:
        warn("Some invoices carry a date in the future.  Check the date format setting.")

    if args.previous:
        blob = open(args.previous, "rb").read() if os.path.exists(args.previous) else None
    else:
        url = os.environ.get("PREVIOUS_URL", "").strip()
        blob = fetch_previous(url) if url else None
    previous = open_previous(blob, password)
    if previous and previous["now"]["open"] >= 10 and not counts["open"] and os.environ.get("ACCEPT_EMPTY", "").lower() != "true":
        fail("The list came back empty although it was not at the last reading.  The account may have lost its access to "
             "the list.  Nothing was published.  If the list really is empty, run the workflow by hand with 'Accept an "
             "empty list' ticked.")
    status = advance(previous, counts, fingerprints(rows, password), moment, cfg)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(encrypt(json.dumps(status, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), password))
    os.replace(tmp, args.out)
    log("The list was read, counted and encrypted.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                       # a traceback could show the server's address in a public log
        if not IN_ACTIONS:
            raise
        where = e.__traceback__
        while where.tb_next:
            where = where.tb_next
        fail(f"Unexpected {type(e).__name__} in {os.path.basename(where.tb_frame.f_code.co_filename)}, line {where.tb_lineno}.")
