import csv
import logging
import shutil
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import analysis
from models import db, ImportLog, Officer, Supplier, Transaction

BASE_DIR = Path(__file__).resolve().parent
INCOMING_DIR = BASE_DIR / "incoming"    # new batches are dropped here
PROCESSED_DIR = BASE_DIR / "processed"  # files that were loaded
REJECTED_DIR = BASE_DIR / "rejected"    # files that could not be read

EXPECTED_HEADER = ["transaction_id", "officer_id", "supplier_id", "amount", "transaction_datetime"]
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_AMOUNT = Decimal("999999999999.99")
STALE_AFTER = timedelta(minutes=10)  # a "running" import older than this is treated as crashed

log = logging.getLogger(__name__)


def pending_files():
    if not INCOMING_DIR.exists():
        return []
    return sorted(p for p in INCOMING_DIR.glob("*.csv") if p.is_file())


def _move(path, folder):
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.move(str(path), str(folder / f"{stamp}_{path.name}"))


def _read_rows(path):
    """Return the rows of a batch file, or None if the file is not a valid batch."""
    if path.stat().st_size > MAX_FILE_BYTES:
        return None
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or any(name not in reader.fieldnames for name in EXPECTED_HEADER):
                return None
            return list(reader)
    except (UnicodeDecodeError, csv.Error):
        return None


def _clean_row(row, officer_ids, supplier_ids):
    """Return (reference, officer_id, supplier_id, amount, datetime) or None if the row is not valid."""
    try:
        ref = (row["transaction_id"] or "").strip()
        officer_id = officer_ids.get((row["officer_id"] or "").strip())
        supplier_id = supplier_ids.get((row["supplier_id"] or "").strip())
        amount = Decimal((row["amount"] or "").strip())
        when = datetime.strptime((row["transaction_datetime"] or "").strip(), "%Y-%m-%d %H:%M:%S")
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return None
    if not ref or len(ref) > 20 or officer_id is None or supplier_id is None:
        return None
    if not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT:
        return None
    return ref, officer_id, supplier_id, amount, when


def run_import(trigger_type, user_id=None):
    """Load every file in the incoming folder, score the new transactions and record the run."""
    files = pending_files()
    if not files:
        return {"ok": True, "import_id": None, "message": "No new files in the incoming folder."}

    # Do not start a second import while one is running
    cutoff = datetime.now() - STALE_AFTER
    ImportLog.query.filter(ImportLog.status == "running", ImportLog.started_at < cutoff).update(
        {"status": "failed"}, synchronize_session=False)
    db.session.commit()
    if ImportLog.query.filter_by(status="running").first() is not None:
        return {"ok": False, "import_id": None, "message": "An import is already running. Try again in a few minutes."}

    import_log = ImportLog(trigger_type=trigger_type, triggered_by=user_id, started_at=datetime.now(),
                           rows_loaded=0, rows_rejected=0, status="running")
    db.session.add(import_log)
    db.session.commit()
    log_id = import_log.import_id

    try:
        officer_ids = {o.officer_code: o.officer_id for o in Officer.query.all()}
        supplier_ids = {s.supplier_code: s.supplier_id for s in Supplier.query.all()}
        seen = {row[0] for row in db.session.query(Transaction.txn_reference).all()}

        loaded = rejected = skipped = 0
        loaded_files, bad_files = [], []
        for path in files:
            rows = _read_rows(path)
            if rows is None:
                bad_files.append(path)
                continue
            for row in rows:
                cleaned = _clean_row(row, officer_ids, supplier_ids)
                if cleaned is None:
                    rejected += 1
                    continue
                ref, officer_id, supplier_id, amount, when = cleaned
                if ref in seen:
                    skipped += 1
                    continue
                seen.add(ref)
                db.session.add(Transaction(txn_reference=ref, officer_id=officer_id, supplier_id=supplier_id,
                                           import_id=log_id, amount=amount, txn_datetime=when))
                loaded += 1
            loaded_files.append(path)
        db.session.commit()

        for path in loaded_files:
            _move(path, PROCESSED_DIR)
        for path in bad_files:
            _move(path, REJECTED_DIR)

        result = analysis.run_analysis(import_id=log_id)

        import_log = db.session.get(ImportLog, log_id)
        import_log.rows_loaded = loaded
        import_log.rows_rejected = rejected
        import_log.status = "completed"
        db.session.commit()
    except Exception:
        log.exception("Import failed")
        db.session.rollback()
        failed = db.session.get(ImportLog, log_id)
        failed.status = "failed"
        db.session.commit()
        return {"ok": False, "import_id": log_id, "message": "The import failed. Nothing was recorded as completed."}

    message = (f"Import finished: {len(loaded_files)} file(s), {loaded} rows loaded, {rejected} rejected, "
               f"{skipped} duplicates skipped, {result['flagged']} new flag(s).")
    if bad_files:
        message += f" {len(bad_files)} file(s) could not be read and were moved to the rejected folder."
    return {"ok": True, "import_id": log_id, "loaded": loaded, "rejected": rejected, "skipped": skipped,
            "flagged": result["flagged"], "message": message}