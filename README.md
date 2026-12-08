# PesaGuard

A web-based behavioural anomaly detection system for public funds disbursement in Kenya.

PesaGuard watches how each payment officer normally pays suppliers and flags payments that break that officer's own pattern. It targets **insider misuse of legitimate access**, which login security and network monitoring tools do not see. It complements IFMIS and does not replace it.

- **Author:** Khisa Nekesa Lilian, Diploma in Business IT, Strathmore University
- **Supervisor:** Mr. Fredrick Barasa
- **Project:** IS Project (final demo, December 2026)

---

## What it does

1. **Imports** batches of payment records (CSV), validates every row, skips duplicates and records each import run.
2. **Scores** each new payment against that officer's earlier payments using three signals, each from 0 (normal) to 1 (very unusual):
   - **Amount:** how many standard deviations the amount is from the officer's usual amount, divided by 3 and capped at 1.
   - **Supplier:** `1 / (1 + times the officer has paid this supplier before)`.
   - **Timing:** `1 - share of the officer's earlier payments made in the same time slot` (working hours Monday to Friday 08:00 to 17:00, or outside them).
3. **Flags** a payment when the strongest of the three signals reaches the threshold (default 0.90).
4. **Lets an Auditor review** each flag, see plain-English reasons and decide (Under review, Confirmed or Dismissed) with a written reason.
5. **Records everything** in a tamper-evident audit log.

An officer is not scored until they have 20 earlier payments. Flags that are Open, Under review or Confirmed are kept out of that officer's history, so suspicious payments cannot make themselves look normal. Dismissed flags rejoin it.

## Roles

| Role | What they can do |
|---|---|
| **Auditor** | Dashboard (KPI cards and charts), filter and review flags, decide with a reason, export the flag list as CSV or Excel. |
| **Process Admin** | Set the threshold (only between 0.70 and 0.95, with a written reason) and the import schedule, run an import now, upload a batch manually, view import history. |
| **Super Admin** | Create, rename, deactivate and reactivate accounts, reset passwords, view the audit log, verify the audit chain. |

Officers do not log in. The system reads their transaction records.

## Security features

- Passwords hashed with bcrypt (minimum 10 characters)
- Role-based access control enforced on the server, with the role read from the database on every request
- Lockout after 5 failed logins in 10 minutes, and a 15-minute idle session timeout
- CSRF token on every form
- New and reset accounts must choose their own password at first sign-in
- Changing a password or deactivating an account ends that account's other sessions
- Hash-chained audit log using HMAC-SHA256 (each entry includes the previous entry's fingerprint) with a **Verify chain** check
- Threshold limited to a fixed band in code, so a blatant anomaly (score 1.0) can never be hidden
- Decisions need a written reason and Confirmed and Dismissed are final
- Accounts are never deleted
- Security headers, parameterised queries through SQLAlchemy, and CSV and Excel formula-injection protection on exports

## Tech stack

Python and Flask, MySQL (SQLAlchemy and PyMySQL), HTML, CSS and JavaScript, Chart.js (served locally from `static/`), APScheduler for the scheduled import, openpyxl for Excel export, bcrypt.

## Project structure

| File | Job |
|---|---|
| `models.py` | The nine database tables |
| `scoring.py` | The three signal functions |
| `analysis.py` | Scoring engine, threshold rules, baselines |
| `importer.py` | CSV validation and loading |
| `auto_import.py` | Scheduler for the daily import |
| `auth.py` | Passwords, lockout, CSRF, role check |
| `audit.py` | Hash-chained audit log |
| `app.py` | App setup, login, request checks |
| `blueprints.py` | Registers the role pages |
| `auditor.py`, `process_admin.py`, `super_admin.py`, `account.py` | The pages for each role |
| `templates/`, `static/` | HTML pages, Chart.js and chart code |
| `generate_dataset.py`, `make_new_batch.py` | Create the simulated dataset and new demo batches |
| `evaluate.py` | Measures detection results against the planted anomalies |
| `test_*.py` | Automated checks |

## Database

Nine tables: `users`, `officers`, `suppliers`, `import_logs`, `transactions`, `baselines`, `flagged_transactions`, `system_settings`, `audit_log_entries`. The `database/` folder holds the export (see the file list there).

## Setup

You need Python 3.10 or newer, MySQL 8 and Git.

### 1. Get the code and install packages

```bash
git clone https://github.com/khisa-nekesa/PesaGuard.git
cd PesaGuard
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

### 2. Create the `.env` file

Create a file named `.env` in the project folder. It is not stored in the repository.

```
DATABASE_URL=mysql+pymysql://USER:PASSWORD@127.0.0.1:3306/pesaguard
SECRET_KEY=put-a-long-random-value-here
AUDIT_KEY=put-another-long-random-value-here
```

To make a random value: `python -c "import secrets; print(secrets.token_hex(32))"`

Optional: `BEHIND_PROXY=1` and `COOKIE_SECURE=1` when hosted behind HTTPS.

**Important:** if you restore the database export, you must use the **same `AUDIT_KEY`** that was used when it was created. With a different key, **Verify chain** will report the log as broken.

### 3. Create the database

Create an empty database named `pesaguard` in MySQL, then choose one:

**Option A: restore the export (quickest).** In MySQL Workbench choose Server, then Data Import, then Import from Self-Contained File, select the `.sql` file from `database/`, pick `pesaguard` as the target schema and start the import.

**Option B: build from scratch.**

```bash
python rebuild_tables.py      # creates the tables (this DROPS existing ones)
python create_users.py        # creates one account per role
python import_data.py         # loads the simulated dataset
python run_analysis.py        # scores the data
```

### 4. Run

```bash
flask --app app run
```

Open http://127.0.0.1:5000 and sign in. If you see the error "10061 actively refused", the MySQL service is not running. Start it in Windows Services.

## Using the demo

1. Sign in as **Process Admin**, then choose **Run import now** or upload a CSV batch. A new batch can be made with `python make_new_batch.py --count 30 --seed 7`, which writes it to the `incoming/` folder.
2. Sign in as **Auditor** to see the new flags, open one and decide with a reason.
3. Sign in as **Super Admin**, open the audit log and use **Verify chain**.

## Tests and evaluation

Each test file prints "All checks passed" when it succeeds:

```bash
python test_analysis.py
python test_audit.py
python test_auth.py
python test_auditor.py
python test_process_admin.py
python test_super_admin.py
```

`python evaluate.py` measures detection on the simulated data (492 transactions, 12 planted anomalies):

- 332 transactions scored, 15 flagged
- 12 of 12 planted anomalies caught
- 3 false alarms, precision 80%

**Caveat:** the anomalies were planted by the author and the threshold was chosen on the same data, so these figures show the method works on simulated data, not how it performs on real IFMIS data.

## Limitations

- The login lockout counter is kept in memory and resets when the app restarts.
- The audit chain alone cannot detect deletion of the newest entries. The fingerprint check covers this when a fingerprint has been written down.
- The data is simulated and the threshold was tuned on it.
- The import reads CSV files. It is not connected to a live IFMIS.

## Screenshots

<!-- Add screenshots here: login, Auditor dashboard, flag detail, Process Admin, audit log -->
