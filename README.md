# Open invoices

A one-page, password-protected dashboard of the invoices that are not finalized in a practice's OpenVPMS system.  It shows how many there are, whether the number is falling, how long they have been open and how much is charged on them.

The page updates itself twice a day, at 08:17 and 20:17, Dhaka time.  Nobody needs to run anything.  The evening reading stands as that day's figure in the trend.

## How it works

1. A scheduled GitHub Action (`.github/workflows/update-dashboard.yml`) starts `scripts/update.py`.
2. `scripts/reader.py` signs in to OpenVPMS, opens **Reporting > Work In Progress**, sets every filter to All, sorts by date, reads every page and signs out.  It opens no invoice and presses nothing that saves.  It accepts the list only when two full passes in a row agree, because reception works while it reads.
3. `scripts/update.py` counts the invoices, compares the list with the one from the last reading, and writes `site/data/status.json.enc`, encrypted with the dashboard password (AES-256-GCM, with a key derived by PBKDF2-SHA256 over 200 000 rounds).  The Action publishes the `site` folder to GitHub Pages.  If anything fails, nothing is published and the previous page stays online.
4. The page asks for the password and decrypts the file in the browser.  The password never leaves the device.

The published file is also the memory of the trend: each run reads it, adds today and publishes it again.

## What is public

This repository, its run logs, the page and the encrypted file are public.  Without the password the file cannot be read.  No client name is in it even after decryption: each open invoice is a date, an amount and a status.  The address of the practice's server is a secret, and the logs carry no figures.

Anyone can download the encrypted file and try passwords against it at leisure, so use four or five random words.

## Setup, once

**First, in OpenVPMS**, give the updater an account that can do nothing but look (Administration > Users): not of the user type Administrator, and with its own password that nobody else uses.  Give it one role with the four authorities OpenVPMS needs to start at all: **Entity Links Create**, **Entity Links Save**, **Preferences Entity Create** and **Preferences Entity Save** (Administration > Roles).  They cover screen preferences only.  Do not use the Base Role, which allows editing invoices.  Without the four, the sign-in is accepted but the program stays blank.  Sign in with the account once and check that **Reporting > Work In Progress** opens.

**Then, in this repository:**

1. **Settings > Pages > Source**: GitHub Actions.
2. **Settings > Secrets and variables > Actions > New repository secret**, one for each:

| Secret | What goes in it |
|---|---|
| `OPENVPMS_URL` | The address of the login page |
| `OPENVPMS_USER` | The updater's user name |
| `OPENVPMS_PASSWORD` | Its password |
| `DASHBOARD_PASSWORD` | A new password for the page: four or five random words |
| `CLINIC_NAME` | Optional.  Shown at the top of the page once it is unlocked |

3. **Actions > Update dashboard > Run workflow**.

If the address starts with `http://`, the user name and password cross the internet unencrypted at every sign-in, by this updater or by anyone working from outside the clinic.  Put HTTPS in front of the server; only `OPENVPMS_URL` has to change here.

## Common tasks

**Update the page now.**  Actions > Update dashboard > Run workflow.

**Change the dashboard password.**  Put the old one in a new secret `DASHBOARD_PASSWORD_PREVIOUS`, change `DASHBOARD_PASSWORD`, run the workflow once, then delete `DASHBOARD_PASSWORD_PREVIOUS`.  That carries the trend over.

**Change what counts as old, or the age bands.**  Edit `old_after_days` and `age_bands` in `config.json`.

## If the page stops updating

The page says so when its figures are more than a day old, and GitHub emails the owner when a run fails.  The error line of the failed run says what went wrong.

- **"refused the sign-in"**: the account's password has changed.  Update `OPENVPMS_PASSWORD`.
- **"could not be reached"**: the server, its internet line or its address.  Try the login page in a browser.
- **"lacks a right OpenVPMS needs to start"**: the account has lost one of the four authorities above.
- **"is not in the menu"** or **"came back empty"**: the account has lost its access to the list.
- **"may have changed"**: OpenVPMS was upgraded and the screen looks different.  `scripts/reader.py` needs an update; it was written against version 2.1.1.

## Files

| Path | Purpose |
|---|---|
| `site/index.html` | The page.  No external libraries |
| `scripts/reader.py` | Reads the list from OpenVPMS |
| `scripts/update.py` | Counts, keeps the trend, encrypts |
| `config.json` | Title, currency, age bands |
| `tests/` | Tests, with a stand-in OpenVPMS server and invented clients.  `python3 -m unittest discover -s tests` |

To look at the page with made-up figures: `python3 tests/simulate.py --password "test password"`, then `cd site && python3 -m http.server 8000`.
