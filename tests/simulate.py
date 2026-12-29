#!/usr/bin/env python3
"""
Write a data file of MADE-UP invoices, to look at the page without the practice system.

  python3 tests/simulate.py --password "test password" [--days 45] [--until 2026-12-30] [--out site/data/status.json.enc]

The file is marked as a demonstration, and the page says so in a banner.
"""
import argparse
import json
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import update as U  # noqa: E402

DHAKA = timezone(timedelta(hours=6))


def simulate(days: int, until: date, password: str, cfg: dict, seed: int = 7) -> dict:
    rng = random.Random(seed)
    start = until - timedelta(days=days - 1)
    open_now, n = [], 0
    for back in range(150):                       # what was already lying open when counting began
        if rng.random() < 0.42:
            n += 1
            open_now.append(new_row(rng, start - timedelta(days=1 + int(back * 0.8)), n, rng.choice(["In Progress", "Completed", "Completed", "On Hold"])))
    status = None
    for i in range(days):
        day = start + timedelta(days=i)
        for _ in range(rng.randint(9, 17)):       # still open when the day closes
            n += 1
            open_now.append(new_row(rng, day, n, rng.choices(["In Progress", "Completed", "On Hold"], [5, 4, 1])[0]))
        push = 1.25 if i > days * 0.72 else 0.86  # a clearing effort near the end
        keep, clear = [], int(13 * push + rng.randint(-3, 3))
        rng.shuffle(open_now)
        for r in open_now:
            age = (day - r["day"]).days
            if clear > 0 and age >= 1 and rng.random() < (0.5 if age <= 4 else 0.12):
                clear -= 1
                continue
            if r["status"] == "In Progress" and age >= 2 and rng.random() < 0.12:
                r["status"] = "Completed"
            keep.append(r)
        open_now = keep
        moment = datetime(day.year, day.month, day.day, 22, 17, tzinfo=DHAKA)
        extra = [{"type": "Counter Sale", "customer": "Counter", "status": "In Progress", "day": day, "amount": 350.0},
                 {"type": "Credit", "customer": "Client 3", "status": "In Progress", "day": day, "amount": 900.0}]
        rows = open_now + extra
        status = U.advance(status, U.tally(rows, day, cfg), U.fingerprints(rows, password), moment, cfg)
    status["demo"] = True
    return status


def new_row(rng: random.Random, day: date, n: int, state: str) -> dict:
    return {"type": "Invoice", "customer": f"Client {n}", "status": state, "day": day,
            "amount": round(rng.lognormvariate(7.9, 0.85) / 10) * 10}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", required=True)
    ap.add_argument("--days", type=int, default=45)
    ap.add_argument("--until", default=date.today().isoformat())
    ap.add_argument("--out", default=os.path.join(ROOT, "site", "data", "status.json.enc"))
    a = ap.parse_args()
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    st = simulate(a.days, date.fromisoformat(a.until), a.password, cfg)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as fh:
        fh.write(U.encrypt(json.dumps(st, ensure_ascii=False).encode("utf-8"), a.password))
    print("demonstration file written")
