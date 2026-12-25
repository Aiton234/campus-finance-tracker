# StudyBudget

A web app that helps university students track income and expenses, set a monthly spending limit and see warnings
before they overspend. Amounts can be entered and shown in tenge (₸) or US dollars ($). English and Russian interface.

Course project: Capstone Project CP 2026, Astana IT University (individual project, Ghani Muratbaev, SE-2403).

## Features (MVP, charter F1–F7)
- F1 Register / log in / log out; every user sees only their own data.
- F2 Add, edit and delete income and expenses (KZT or USD) with notes. An edit keeps the exchange rate from entry time.
- F3 Default categories (created in the user's language) plus custom categories: add, rename, delete
  (transactions of a deleted category are kept as "uncategorised").
- F4 Monthly limit and per-category limits for each month.
- F5 Dashboard: income, expenses, balance, money left to spend, doughnut chart by category, transactions grouped by day.
- F6 Warnings at exactly 75%, 90% and 100% of a limit (monthly and per category), plus the amount over the limit.
- F7 CSV export of the month ("Download CSV" tile; opens in Excel).
- "How much can I spend per day": the rest of the monthly limit divided by the days left, today included.
- Regular payments and income (dormitory, internet, stipend): due dates, "late" marks, one button to record the payment.
  Money for payments still ahead this month is not counted in the amount per day.
- Comparison with previous months: six months of expenses and the largest changes by category. An unfinished month is
  compared with the same days of the previous one.
- Settings: theme, currencies, warning levels (75% and 90% by default), copying limits to a new month, page size and more.
- Account page: e-mail, password change, deleting all money data or the whole account (both ask for the password).
  `export.csv?month=all` downloads everything first.
- Password reset by e-mail link (works once, for one hour). The e-mail is optional at registration.
- Bank statement import: upload a Kaspi Gold PDF statement; every operation is read, a category is suggested
  (keywords such as Magnum → Food, Yandex Go → Transport, plus rules learned from the user's own corrections),
  duplicates are detected, and nothing is saved until the user confirms the list. The file is not stored.
- Receipt QR scan: the QR code of a fiscal receipt (Kazakhstan OFD, e.g. consumer.oofd.kz) is decoded in the browser
  (camera or photo, jsQR); the amount and date fill the add form, the user chooses the category.
  The camera needs HTTPS or localhost; on a phone over plain HTTP use "Upload photo".
- Display currency switch (KZT / USD). The USD rate comes from the National Bank of Kazakhstan feed
  (`python manage.py update_rates`); until the first download a fallback rate from `FALLBACK_USD_KZT` is used.
  Each transaction stores the rate used at entry time, so old reports never change.
- Quick entry without page reloads (HTMX): amount → category → Save, three interactions from the dashboard.
- Responsive interface (phone and desktop), light and dark theme (follows the system), English and Russian.

## Run on Windows (PowerShell, Python 3.14)
```powershell
git clone https://github.com/Aiton234/campus-finance-tracker.git
cd campus-finance-tracker
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env          # contains DJANGO_DEBUG=1 for local work
python manage.py migrate
python manage.py update_rates   # optional, needs internet
python manage.py seed_demo      # optional: "demo" user with sample data, prints the password
python manage.py runserver
```
Open http://127.0.0.1:8000/ and create an account. Language: EN/RU buttons in the header.

## Tests and checks
```powershell
pytest budget --cov=budget      # 159 tests
ruff check .
bandit -q -r budget config -c pyproject.toml
pip-audit -r requirements.txt
```
The same steps run in GitHub Actions (`.github/workflows/ci.yml`).

On Windows, bandit may not apply `exclude_dirs` to `budget\tests` (backslash paths) and then reports `assert` in tests;
add `-x "*\tests\*"` locally. CI on Linux is not affected.

After editing `locale/ru/LC_MESSAGES/django.po`, rebuild the `.mo` file with `python scripts/compile_messages.py`
(no GNU gettext needed);
`python scripts/missing_translations.py` lists strings without a translation. Note: in `{% trans %}` strings a literal `%` must be written as `%%` in the `.po` msgid.

## Performance
```powershell
python manage.py benchmark_dashboard                                  # 5,000 transactions, 100 requests
python manage.py benchmark_dashboard --log docs/performance-log.csv   # also save every measured time
```
Charter target: p95 under 500 ms with 5,000 transactions on the development machine. The command uses a temporary
user and rolls everything back; it exits with code 1 if the target is missed.

| Date | System | Rows | Requests | Median | p95 | Slowest |
|------|--------|------|----------|--------|-----|---------|
| 2026-12-25 | Windows 11, Python 3.14.7, SQLite, DEBUG on | 5,000 | 60 | 71.3 ms | 83.0 ms | 84.3 ms |

All times are in `docs/performance-log.csv`. They cover the whole Django application but not the network, and were
measured on SQLite, not on PostgreSQL.

## E-mail for password reset
On a development server (`DJANGO_DEBUG=1`) the letter with the link is printed in the server window.
To send real letters set `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL`
(see `.env.example`).

## Docker with PostgreSQL
Create `.env` with `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD` (long random values), then `docker compose up --build`.
For a real deployment put the app behind HTTPS and remove `DJANGO_SSL_REDIRECT: "0"` from `docker-compose.yml`.

## Project layout
- `budget/models.py` – data model (Category, Transaction, MonthlyLimit, CategoryLimit, ExchangeRate)
- `budget/services.py` – money conversion, monthly summary, limit status, NBRK rate parsing
- `budget/throttle.py` – limit of failed logins and reset letters
- `budget/planning.py` – regular payments, limits of a new month, comparison of months
- `budget/account.py` – account page, password change and reset, deleting data
- `budget/importers.py` – statement parsing (pypdf), automatic categories, receipt QR parsing
- `budget/views.py`, `forms.py`, `templates/` – web layer (HTMX returns the `_dashboard.html` fragment)
- `static/css/app.css`, `dark.css` – the whole design (no inline styles: the CSP allows only own files); its rules are in `CLAUDE.md`
- `budget/tests/` – unit and integration tests
- `docs/ai-log.md` – AI usage log required by the course

## Security notes
Passwords hashed by Django (min. length 10), CSRF protection on all POSTs, per-user data isolation (tested),
Content-Security-Policy without inline scripts, XML feed parsed with `defusedxml`, CSV export protected against
formula injection, no secrets in the repository.
Password guessing is limited (site and admin login): 5 failures for one name from one address, or 30 from one address,
within 15 minutes. Behind a reverse proxy set `DJANGO_TRUST_PROXY=1`, otherwise all visitors count as one address.

## Known limitations
- Real reset letters were not sent through an SMTP server yet; the flow is tested with Django's test mailbox and the console.
- Accounts created without an e-mail can restore a password only with `python manage.py changepassword <name>`.
- The live NBRK feed could not be called from the build environment; parsing is tested on a sample document. Run
  `update_rates` once and check the printed rate against nationalbank.kz.
- The UI was checked in a desktop browser (light/dark, phone width 375 px, EN/RU); not yet tested in Safari/iOS.
- The dashboard shows the latest 50 transactions of a month, with a "Show more" link for the rest.
- Statement import was tested on a synthetic PDF in the Kaspi layout (`budget/tests/fixtures`), not on a real
  statement. If a real statement is not recognised, compare its text with the format described in `importers.py`.
- Receipt QR codes give only the total and the date (no shop name), so the category is chosen by the user.
- Fallback rate 469.33 ₸ per USD is from 12–14 December 2026 and must be refreshed.

## Third-party files
- Chart.js (MIT), htmx (BSD-2), jsQR 1.4.0 (Apache-2.0) in `static/vendor/`
- Manrope (text) and Literata (headings, amounts, the ₸ sign) fonts, both SIL OFL 1.1, via Fontsource, in `static/fonts/`
