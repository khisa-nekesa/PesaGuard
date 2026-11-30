import csv
import re
import shutil
import tempfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import analysis
import audit
import auth
import auto_import
import importer
from app import app
from models import (db, AuditLogEntry, Baseline, FlaggedTransaction, ImportLog, Officer, Supplier,
                    SystemSetting, Transaction, User)

# Importing the app starts the background scheduler. Stop it, so a scheduled import cannot fire during the test.
if auto_import._scheduler.running:
    auto_import._scheduler.shutdown(wait=False)

PASSWORD = "Test-password-123"
failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


def token(client, path="/process-admin"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(username):
    client = app.test_client()
    page = client.get("/login").get_data(as_text=True)
    t = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/login", data={"username": username, "password": PASSWORD, "csrf_token": t})
    return client


def post(client, path, **data):
    return client.post(path, data={**data, "csrf_token": token(client)}, follow_redirects=True)


def current_schedule():
    db.session.expire_all()
    row = SystemSetting.query.first()
    return (row.import_schedule if row is not None else None) or "manual"


def save(client, threshold, reason="", schedule=None):
    """Post the Save settings form. Unless a schedule is given, the schedule is left as it is."""
    schedule = schedule or current_schedule()
    at = auto_import.schedule_time(schedule)
    return post(client, "/process-admin/settings", threshold=str(threshold), reason=reason,
                schedule_mode="daily" if at else "manual", schedule_time=at or "02:00")


def upload(client, content, filename):
    return client.post("/process-admin/upload",
                       data={"batch_file": (BytesIO(content), filename), "csrf_token": token(client)},
                       content_type="multipart/form-data", follow_redirects=True)


def batch_bytes(rows):
    lines = [",".join(importer.EXPECTED_HEADER)] + [",".join(str(v) for v in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def write_batch(folder, name, rows):
    with open(folder / name, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(importer.EXPECTED_HEADER)
        writer.writerows(rows)


def weekdays(start, count):
    day, found = start, []
    while len(found) < count:
        if day.weekday() < 5:
            found.append(day)
        day += timedelta(days=1)
    return found


tmp = Path(tempfile.mkdtemp())
saved_dirs = (importer.INCOMING_DIR, importer.PROCESSED_DIR, importer.REJECTED_DIR)
importer.INCOMING_DIR, importer.PROCESSED_DIR, importer.REJECTED_DIR = tmp / "incoming", tmp / "processed", tmp / "rejected"
importer.INCOMING_DIR.mkdir()

app.config["TESTING"] = True
with app.app_context():
    start_audit = db.session.query(db.func.max(AuditLogEntry.log_id)).scalar() or 0
    start_import = db.session.query(db.func.max(ImportLog.import_id)).scalar() or 0
    original = SystemSetting.query.first()
    original_values = None if original is None else (original.threshold, original.updated_by,
                                                     original.updated_at, original.import_schedule)
    original_threshold = analysis.current_threshold()
    new_threshold = 0.80 if abs(original_threshold - 0.85) < 0.01 else 0.85

    User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
    for name, role in (("t_proc", "process_admin"), ("t_aud", "auditor")):
        db.session.add(User(username=name, email=f"{name}@test.local",
                            password_hash=auth.hash_password(PASSWORD), role=role))
    officer = Officer(officer_code="TOFF1", name="Test Officer", department="Test")
    supplier = Supplier(supplier_code="TSUP1", name="Test Supplier")
    db.session.add_all([officer, supplier])
    db.session.commit()
    auth.reset_throttle()

    try:
        anon = app.test_client()
        check("page redirects when not signed in", anon.get("/process-admin").status_code == 302)
        aud = sign_in("t_aud")
        check("auditor cannot open the process admin page", aud.get("/process-admin").status_code == 403)
        t = token(aud, "/auditor")
        r = aud.post("/process-admin/settings", data={"threshold": "0.80", "reason": "an auditor trying this",
                                                      "schedule_mode": "manual", "csrf_token": t})
        check("auditor cannot save settings", r.status_code == 403)
        r = aud.post("/process-admin/import", data={"csrf_token": t})
        check("auditor cannot run an import", r.status_code == 403)
        r = aud.post("/process-admin/upload", data={"csrf_token": t})
        check("auditor cannot upload a file", r.status_code == 403)

        proc = sign_in("t_proc")
        r = proc.get("/process-admin")
        page = r.get_data(as_text=True)
        check("process admin sees the page with the threshold and the import history",
              r.status_code == 200 and f"{original_threshold:.2f}" in page and "Import history" in page)
        check("the page has the settings form and the manual upload form",
              "Save settings" in page and "Upload and import" in page)

        # ---- threshold
        for bad in ("0.99", "0.50", "abc", "", "1.0"):
            r = save(proc, bad, "a long enough reason here")
            check(f"threshold {bad!r} is refused", b"Threshold must be" in r.data)
        r = save(proc, new_threshold, "short")
        check("a too-short reason is refused", b"Please write a reason" in r.data)
        db.session.expire_all()
        check("refused changes leave the threshold alone", analysis.current_threshold() == original_threshold)

        r = save(proc, original_threshold, "same value as before")
        check("saving without any change is refused", b"Nothing to save" in r.data)

        r = save(proc, new_threshold, "Fewer false alarms during the pilot")
        db.session.expire_all()
        check("a valid change is saved", abs(analysis.current_threshold() - new_threshold) < 0.001)
        entry = (AuditLogEntry.query.filter(AuditLogEntry.log_id > start_audit, AuditLogEntry.action == "threshold_changed")
                 .order_by(AuditLogEntry.log_id.desc()).first())
        check("the change is in the audit log with old value, new value and reason",
              entry is not None and f"{original_threshold:.2f} to {new_threshold:.2f}" in entry.reason
              and "false alarms" in entry.reason)
        check("the page shows the new value and who changed it",
              f"{new_threshold:.2f}" in r.get_data(as_text=True) and "t_proc" in r.get_data(as_text=True))

        SystemSetting.query.first().threshold = 1.5   # someone edits the database directly
        db.session.commit()
        check("a tampered value in the database is held inside the allowed range",
              analysis.current_threshold() == analysis.MAX_THRESHOLD)
        SystemSetting.query.first().threshold = new_threshold
        db.session.commit()

        # ---- schedule
        r = save(proc, new_threshold, schedule="daily 02:30")   # only the schedule changes, so no reason is needed
        check("a schedule change is saved without a reason", current_schedule() == "daily 02:30")
        entry = (AuditLogEntry.query.filter(AuditLogEntry.log_id > start_audit, AuditLogEntry.action == "schedule_changed")
                 .order_by(AuditLogEntry.log_id.desc()).first())
        check("the schedule change is in the audit log", entry is not None and "daily 02:30" in entry.reason)
        check("the page shows the schedule", "daily at 02:30" in r.get_data(as_text=True))

        r = post(proc, "/process-admin/settings", threshold=str(new_threshold), reason="",
                 schedule_mode="daily", schedule_time="25:99")
        check("an invalid time is refused", b"valid time" in r.data and current_schedule() == "daily 02:30")
        r = post(proc, "/process-admin/settings", threshold=str(new_threshold), reason="",
                 schedule_mode="daily", schedule_time="")
        check("a missing time is refused", b"valid time" in r.data and current_schedule() == "daily 02:30")

        save(proc, new_threshold, schedule="manual")
        check("the schedule can be set back to manual", current_schedule() == "manual")

        # ---- import
        r = post(proc, "/process-admin/import")
        check("running an import with no files says so", b"No new files" in r.data)

        days = weekdays(datetime(2026, 2, 2), 26)
        rows = []
        for i in range(25):
            rows.append((f"TTX{i + 1:04d}", "TOFF1", "TSUP1", 100000 + (i % 5 - 2) * 1000,
                         days[i].strftime("%Y-%m-%d") + " 10:00:00"))
        rows.append(("TTX0026", "TOFF1", "TSUP1", 450000, days[25].strftime("%Y-%m-%d") + " 10:00:00"))
        rows.append(("TTX0027", "TOFF9", "TSUP1", 100000, "2026-03-20 10:00:00"))       # unknown officer
        rows.append(("TTX0028", "TOFF1", "TSUP1", "abc", "2026-03-20 10:00:00"))         # bad amount
        rows.append(("TTX0029", "TOFF1", "TSUP1", -5, "2026-03-20 10:00:00"))            # negative amount
        rows.append(("TTX0001", "TOFF1", "TSUP1", 100000, "2026-03-20 10:00:00"))        # duplicate reference
        write_batch(importer.INCOMING_DIR, "batch1.csv", rows)
        check("the page counts the waiting file", ">1<" in proc.get("/process-admin").get_data(as_text=True))

        r = post(proc, "/process-admin/import")
        page = r.get_data(as_text=True)
        db.session.expire_all()
        log = ImportLog.query.filter(ImportLog.import_id > start_import).order_by(ImportLog.import_id.desc()).first()
        proc_user = User.query.filter_by(username="t_proc").first()
        check("the import is recorded with loaded and rejected counts, by the right user",
              log is not None and log.rows_loaded == 26 and log.rows_rejected == 3
              and log.status == "completed" and log.triggered_by == proc_user.user_id)
        check("the summary message is shown", "26 rows loaded" in page and "3 rejected" in page and "1 duplicates skipped" in page)
        flagged = (FlaggedTransaction.query.join(Transaction, FlaggedTransaction.transaction_id == Transaction.transaction_id)
                   .filter(Transaction.officer_id == officer.officer_id).all())
        flagged_refs = [db.session.get(Transaction, f.transaction_id).txn_reference for f in flagged]
        check("only the planted spike was flagged, none of the normal payments", flagged_refs == ["TTX0026"])
        check("the loaded file moved to the processed folder",
              not list(importer.INCOMING_DIR.glob("*.csv")) and len(list(importer.PROCESSED_DIR.glob("*batch1.csv"))) == 1)
        check("the import is in the audit log",
              AuditLogEntry.query.filter(AuditLogEntry.log_id > start_audit, AuditLogEntry.action == "import_run").count() == 1)
        check("the history table shows the new run", "completed" in page)

        r = post(proc, "/process-admin/import")
        check("running again with no files does nothing", b"No new files" in r.data)

        # ---- a file that is not a batch
        (importer.INCOMING_DIR / "notes.csv").write_text("a,b,c\n1,2,3\n")
        r = post(proc, "/process-admin/import")
        check("a file with the wrong columns is moved to the rejected folder",
              len(list(importer.REJECTED_DIR.glob("*notes.csv"))) == 1 and b"could not be read" in r.data)

        # ---- one import at a time
        write_batch(importer.INCOMING_DIR, "batch2.csv", [("TTX0100", "TOFF1", "TSUP1", 100000, "2026-04-01 10:00:00")])
        busy = ImportLog(trigger_type="manual", started_at=datetime.now(), rows_loaded=0, rows_rejected=0, status="running")
        db.session.add(busy)
        db.session.commit()
        r = post(proc, "/process-admin/import")
        check("a second import is refused while one is running",
              b"already running" in r.data and len(list(importer.INCOMING_DIR.glob("*.csv"))) == 1)
        db.session.delete(busy)
        db.session.commit()
        (importer.INCOMING_DIR / "batch2.csv").unlink()

        # ---- manual upload
        r = upload(proc, b"just some text", "notes.txt")
        check("a file that is not a .csv is refused", b"Only .csv files" in r.data
              and not list(importer.INCOMING_DIR.glob("*")))
        r = post(proc, "/process-admin/upload")
        check("an upload with no file chosen is refused", b"Please choose a CSV file" in r.data)

        good = batch_bytes([("TTX0200", "TOFF1", "TSUP1", 100000, "2026-04-02 10:00:00")])
        r = upload(proc, good, "my batch.csv")
        db.session.expire_all()
        check("a valid upload is loaded", b"1 rows loaded" in r.data
              and Transaction.query.filter_by(txn_reference="TTX0200").count() == 1)
        entry = (AuditLogEntry.query.filter(AuditLogEntry.log_id > start_audit, AuditLogEntry.action == "import_run")
                 .order_by(AuditLogEntry.log_id.desc()).first())
        check("the upload is in the audit log", entry is not None and entry.reason.startswith("manual upload"))
        check("the uploaded file is not left in the incoming folder", not list(importer.INCOMING_DIR.glob("*")))

        r = upload(proc, good, "my batch again.csv")
        check("uploading the same batch again loads nothing new", b"0 rows loaded" in r.data and b"1 duplicates skipped" in r.data)

        r = upload(proc, b"a,b,c\n1,2,3\n", "wrong columns.csv")
        check("an upload with the wrong columns is moved to the rejected folder",
              b"could not be read" in r.data and len(list(importer.REJECTED_DIR.glob("*.csv"))) == 2)

        check("the audit chain is still valid", audit.verify_chain()["ok"])
    finally:
        db.session.rollback()
        test_txn_ids = [t.transaction_id for t in Transaction.query.filter_by(officer_id=officer.officer_id)]
        if test_txn_ids:
            FlaggedTransaction.query.filter(FlaggedTransaction.transaction_id.in_(test_txn_ids)).delete(synchronize_session=False)
        Transaction.query.filter_by(officer_id=officer.officer_id).delete(synchronize_session=False)
        Baseline.query.filter_by(officer_id=officer.officer_id).delete(synchronize_session=False)
        ImportLog.query.filter(ImportLog.import_id > start_import).delete(synchronize_session=False)
        Officer.query.filter_by(officer_code="TOFF1").delete(synchronize_session=False)
        Supplier.query.filter_by(supplier_code="TSUP1").delete(synchronize_session=False)
        AuditLogEntry.query.filter(AuditLogEntry.log_id > start_audit).delete(synchronize_session=False)
        row = SystemSetting.query.first()
        if row is not None:
            if original_values is None:
                db.session.delete(row)
            else:
                row.threshold, row.updated_by, row.updated_at, row.import_schedule = original_values
        User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
        db.session.commit()
        auth.reset_throttle()
        shutil.rmtree(tmp, ignore_errors=True)
        importer.INCOMING_DIR, importer.PROCESSED_DIR, importer.REJECTED_DIR = saved_dirs

    check("the real data is back as it was", audit.verify_chain()["ok"])

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed")