import csv
from datetime import datetime
from decimal import Decimal

from app import app
from models import db, Officer, Supplier, Transaction, ImportLog

with app.app_context():
    # Open an import log first, so every run is recorded
    log = ImportLog(
        trigger_type="manual",
        started_at=datetime.now(),
        rows_loaded=0,
        rows_rejected=0,
        status="running",
    )
    db.session.add(log)
    db.session.commit()
    log_id = log.import_id

    try:
        # Step 1: officers first
        with open("officers.csv", newline="") as f:
            for r in csv.DictReader(f):
                if Officer.query.filter_by(officer_code=r["officer_code"]).first() is None:
                    db.session.add(Officer(
                        officer_code=r["officer_code"],
                        name=r["name"],
                        department=r["department"],
                    ))

        # Step 2: suppliers second
        with open("suppliers.csv", newline="") as f:
            for r in csv.DictReader(f):
                if Supplier.query.filter_by(supplier_code=r["supplier_code"]).first() is None:
                    db.session.add(Supplier(
                        supplier_code=r["supplier_code"],
                        name=r["name"],
                    ))

        db.session.commit()

        # Look up the integer ID that belongs to each code
        officer_ids = {o.officer_code: o.officer_id for o in Officer.query.all()}
        supplier_ids = {s.supplier_code: s.supplier_id for s in Supplier.query.all()}
        existing = {row[0] for row in db.session.query(Transaction.txn_reference).all()}

        # Step 3: transactions last
        with open("ifms_transactions.csv", newline="") as f:
            rows = list(csv.DictReader(f))

        added = 0
        skipped = 0
        rejected = 0
        for r in rows:
            ref = r["transaction_id"]
            if ref in existing:
                skipped += 1
                continue
            oid = officer_ids.get(r["officer_id"])
            sid = supplier_ids.get(r["supplier_id"])
            if oid is None or sid is None:
                rejected += 1
                continue
            db.session.add(Transaction(
                txn_reference=ref,
                officer_id=oid,
                supplier_id=sid,
                import_id=log_id,
                amount=Decimal(r["amount"]),
                txn_datetime=datetime.strptime(r["transaction_datetime"], "%Y-%m-%d %H:%M:%S"),
            ))
            added += 1

        log = db.session.get(ImportLog, log_id)
        log.rows_loaded = added
        log.rows_rejected = rejected
        log.status = "completed"
        db.session.commit()
        print(f"Added {added} transactions, skipped {skipped} already in the database, rejected {rejected}")

    except Exception:
        db.session.rollback()
        failed = db.session.get(ImportLog, log_id)
        failed.status = "failed"
        db.session.commit()
        raise