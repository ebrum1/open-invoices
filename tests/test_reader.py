import os
import sys
import unittest
from collections import Counter
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tests")]
import mock_openvpms as M  # noqa: E402
import reader as R  # noqa: E402


def key(r):
    return (r["type"], r["customer"], r["status"], r["day"], round(r["amount"], 2))


class Reader(unittest.TestCase):
    def read(self, clinic, password=M.PASSWORD, suffix=""):
        server, url = M.serve(clinic)
        os.environ.update(OPENVPMS_URL=url + suffix, OPENVPMS_USER=M.USER, OPENVPMS_PASSWORD=password)
        try:
            return R.read_open_charges()
        finally:
            server.shutdown()
            server.server_close()

    def test_reads_every_charge_once_over_several_pages(self):
        for n in (46, 60, 121):                  # a part page, exactly full pages, many pages
            clinic = M.Clinic(M.make_rows(n))
            got = self.read(clinic, suffix="/login")
            self.assertEqual(Counter(map(key, got)), Counter(map(key, clinic.rows)))
            self.assertEqual(clinic.logouts, 1)

    def test_one_page_and_empty_list(self):
        self.assertEqual(len(self.read(M.Clinic(M.make_rows(7)))), 7)
        self.assertEqual(self.read(M.Clinic([])), [])

    def test_a_change_at_any_moment_still_gives_one_true_list(self):
        for n in (41, 46):                       # with 41, the last page itself disappears
            for moment in range(3, 10):
                clinic = M.Clinic(M.make_rows(n), change_after=moment)
                got = self.read(clinic)
                self.assertEqual(Counter(map(key, got)), Counter(map(key, clinic.rows)), f"{n} rows, change at query {moment}")

    def test_a_list_limited_to_some_dates_is_refused(self):
        for text in ("30/12/2026", "Dec 30, 2026"):
            with self.assertRaises(R.ReadError) as c:
                self.read(M.Clinic(M.make_rows(5), date_field=text))
            self.assertIn("filters", str(c.exception))

    def test_tries_again_when_the_sign_in_is_lost(self):
        self.assertEqual(len(self.read(M.Clinic(M.make_rows(5), bounces=2))), 5)
        with self.assertRaises(R.ReadError) as c:
            self.read(M.Clinic(M.make_rows(5), bounces=3))
        self.assertIn("three times", str(c.exception))

    def test_wrong_password_says_so_without_the_address(self):
        with self.assertRaises(R.ReadError) as c:
            self.read(M.Clinic([]), password="wrong")
        self.assertIn("refused the sign-in", str(c.exception))
        self.assertNotIn("127.0.0.1", str(c.exception))

    def test_an_account_without_the_starting_rights_says_so(self):
        patience, R.STEP_SECONDS = R.STEP_SECONDS, 3
        try:
            with self.assertRaises(R.ReadError) as c:
                self.read(M.Clinic(M.make_rows(5), no_rights=True))
            self.assertIn("lacks a right", str(c.exception))
        finally:
            R.STEP_SECONDS = patience

    def test_unreachable_server_says_so_without_the_address(self):
        os.environ.update(OPENVPMS_URL="http://127.0.0.1:9/openvpms", OPENVPMS_USER="u", OPENVPMS_PASSWORD="p")
        with self.assertRaises(R.ReadError) as c:
            R.read_open_charges()
        self.assertNotIn("127.0.0.1", str(c.exception))

    def test_values(self):
        self.assertEqual(R.parse_amount("$313,670.50"), 313670.5)
        self.assertEqual(R.parse_amount("-$20.00"), -20.0)
        self.assertEqual(R.parse_day("12/04/2025"), date(2025, 4, 12))
        for bad in ("04/13/2026", "Apr 12, 2025"):
            with self.assertRaises(R.ReadError):
                R.parse_day(bad)


if __name__ == "__main__":
    unittest.main()
