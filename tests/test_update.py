import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import update as U  # noqa: E402

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as _fh:
    CFG = json.load(_fh)
DHAKA = timezone(timedelta(hours=6))
TODAY = date(2026, 12, 30)


def row(customer, day, status="In Progress", amount=100.0, kind="Invoice"):
    return {"type": kind, "customer": customer, "status": status, "day": day, "amount": amount}


def write(folder, rows):
    with open(os.path.join(folder, "rows.json"), "w", encoding="utf-8") as fh:
        json.dump([{**r, "day": r["day"].isoformat()} for r in rows], fh)


def ago(n):
    return TODAY - timedelta(days=n)


class Tally(unittest.TestCase):
    def test_counts_only_invoices_and_reports_the_rest(self):
        t = U.tally([row("A", TODAY), row("B", TODAY, kind="Credit"), row("C", TODAY, kind="Counter Sale")], TODAY, CFG)
        self.assertEqual((t["open"], t["other_open"]), (1, {"Credit": 1, "Counter Sale": 1}))

    def test_age_bands_meet_without_gap_or_overlap(self):
        ages = [0, 1, 7, 8, 30, 31, 90, 91, 400]
        t = U.tally([row(f"c{a}", ago(a)) for a in ages], TODAY, CFG)
        self.assertEqual({k: v["n"] for k, v in t["by_band"].items()}, {"today": 1, "d1_7": 2, "d8_30": 2, "d31_90": 2, "d91": 2})
        self.assertEqual(sum(v["n"] for v in t["by_band"].values()), t["open"])

    def test_old_means_more_than_seven_days(self):
        t = U.tally([row("a", ago(7)), row("b", ago(8), "Completed", 250.5)], TODAY, CFG)
        self.assertEqual((t["old"], t["old_value"], t["old_by_status"], t["oldest"]), (1, 250.5, {"Completed": 1}, ago(8).isoformat()))

    def test_every_breakdown_adds_up_to_the_total(self):
        rows = [row(f"c{i}", ago(i * 3), ["In Progress", "On Hold", "Completed"][i % 3], 10.1 * i) for i in range(40)]
        t = U.tally(rows, TODAY, CFG)
        self.assertEqual(sum(v["n"] for v in t["by_status"].values()), 40)
        self.assertEqual(sum(sum(v.values()) for v in t["band_status"].values()), 40)
        self.assertAlmostEqual(sum(v["value"] for v in t["by_band"].values()), t["value"], places=1)

    def test_client_concentration_and_the_list(self):
        t = U.tally([row("A", ago(3), amount=10), row("a ", ago(1), amount=20), row("B", TODAY, amount=70), row("C", TODAY, kind="Credit", amount=999)], TODAY, CFG)
        self.assertEqual(t["clients"], {"n": 2, "most": 2, "top5_value": 100.0})
        self.assertEqual(t["list"], [["2026-12-27", 10.0, "In Progress"], ["2026-12-29", 20.0, "In Progress"], ["2026-12-30", 70.0, "In Progress"]])

    def test_an_empty_list_is_zero_not_an_error(self):
        t = U.tally([], TODAY, CFG)
        self.assertEqual((t["open"], t["old"], t["oldest"]), (0, 0, None))


class Trend(unittest.TestCase):
    def step(self, prev, rows, moment):
        return U.advance(prev, U.tally(rows, moment.astimezone(DHAKA).date(), CFG), U.fingerprints(rows, "pw"), moment, CFG)

    def test_opened_and_cleared_between_readings(self):
        a, b, c = row("A", TODAY), row("B", ago(1)), row("C", TODAY)
        s1 = self.step(None, [a, b], datetime(2026, 12, 30, 9, tzinfo=DHAKA))
        self.assertTrue(s1["daily"][-1]["first"])
        s2 = self.step(s1, [a, c], datetime(2026, 12, 30, 10, tzinfo=DHAKA))
        d = s2["daily"][-1]
        self.assertEqual((len(s2["daily"]), d["opened"], d["cleared"], d["open"]), (1, 1, 1, 2))
        s3 = self.step(s2, [a, c], datetime(2026, 12, 31, 8, tzinfo=DHAKA))
        self.assertEqual([x["day"] for x in s3["daily"]], ["2026-12-30", "2026-12-31"])
        self.assertEqual((s3["daily"][-1]["opened"], s3["daily"][-1]["cleared"], s3["since"]), (0, 0, "2026-12-30"))

    def test_change_of_status_or_amount_is_not_a_new_invoice(self):
        s1 = self.step(None, [row("A", TODAY)], datetime(2026, 12, 30, 9, tzinfo=DHAKA))
        s2 = self.step(s1, [row("A", TODAY, "Completed", 900)], datetime(2026, 12, 30, 10, tzinfo=DHAKA))
        self.assertEqual((s2["daily"][-1]["opened"], s2["daily"][-1]["cleared"]), (0, 0))

    def test_two_invoices_for_one_client_on_one_day(self):
        s1 = self.step(None, [row("A", TODAY), row("A", TODAY)], datetime(2026, 12, 30, 9, tzinfo=DHAKA))
        s2 = self.step(s1, [row("A", TODAY)], datetime(2026, 12, 30, 10, tzinfo=DHAKA))
        self.assertEqual(s2["daily"][-1]["cleared"], 1)

    def test_day_changes_at_midnight_in_dhaka(self):
        s = self.step(None, [], datetime(2026, 12, 30, 18, 30, tzinfo=timezone.utc))
        self.assertEqual(s["today"], "2026-12-31")


class Privacy(unittest.TestCase):
    def test_no_client_name_in_the_file_even_before_encryption(self):
        rows = [row("Rahman, Unusualname", TODAY)]
        s = U.advance(None, U.tally(rows, TODAY, CFG), U.fingerprints(rows, "pw"), datetime(2026, 12, 30, 9, tzinfo=DHAKA), CFG)
        self.assertNotIn("unusualname", json.dumps(s).lower())

    def test_fingerprint_depends_on_the_password(self):
        r = [row("A", TODAY)]
        self.assertNotEqual(U.fingerprints(r, "one"), U.fingerprints(r, "two"))
        self.assertIsInstance(U.fingerprints(r, "one"), Counter)


class Encryption(unittest.TestCase):
    def test_round_trip_and_wrong_password(self):
        blob = U.encrypt(b'{"x":1}', "right")
        self.assertEqual(U.decrypt(blob, "right"), b'{"x":1}')
        with self.assertRaises(Exception):
            U.decrypt(blob, "wrong")

    def run_script(self, tmp, *extra, env=None):
        return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "update.py"), "--rows", os.path.join(tmp, "rows.json"),
                               "--out", os.path.join(tmp, "out.enc"), *extra], capture_output=True, text=True, env={**os.environ, **(env or {})})

    def test_whole_run_and_a_changed_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, [row("A", TODAY)])
            prev = os.path.join(tmp, "prev.enc")
            r = self.run_script(tmp, "--password", "a long test password", "--previous", prev, "--now", "2026-12-30T09:00:00+06:00")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            os.replace(os.path.join(tmp, "out.enc"), prev)
            lost = self.run_script(tmp, "--password", "a different password", "--previous", prev)
            self.assertNotEqual(lost.returncode, 0)                       # never drop the trend silently
            self.assertFalse(os.path.exists(os.path.join(tmp, "out.enc")))
            kept = self.run_script(tmp, "--password", "a different password", "--previous", prev, "--now", "2026-12-31T09:00:00+06:00",
                                   env={"DASHBOARD_PASSWORD_PREVIOUS": "a long test password"})
            self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
            with open(os.path.join(tmp, "out.enc"), "rb") as fh:
                s = json.loads(U.decrypt(fh.read(), "a different password"))
            self.assertEqual((len(s["daily"]), s["since"]), (2, "2026-12-30"))

    def test_a_list_that_suddenly_comes_back_empty_is_not_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            prev = os.path.join(tmp, "prev.enc")
            write(tmp, [row(f"C{i}", TODAY) for i in range(12)])
            self.run_script(tmp, "--password", "a long test password", "--previous", prev, "--now", "2026-12-30T09:00:00+06:00")
            os.replace(os.path.join(tmp, "out.enc"), prev)
            write(tmp, [])
            args = ("--password", "a long test password", "--previous", prev, "--now", "2026-12-30T10:00:00+06:00")
            self.assertNotEqual(self.run_script(tmp, *args).returncode, 0)
            self.assertFalse(os.path.exists(os.path.join(tmp, "out.enc")))
            self.assertEqual(self.run_script(tmp, *args, env={"ACCEPT_EMPTY": "true"}).returncode, 0)

    def test_the_log_carries_no_figures(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, [row(f"C{i}", TODAY) for i in range(37)])
            r = self.run_script(tmp, "--password", "a long test password", "--now", "2026-12-30T09:00:00+06:00")
            self.assertNotIn("37", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
