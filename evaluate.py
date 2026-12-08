import csv

from app import app
from models import db, Transaction, FlaggedTransaction

with app.app_context():
    planted = {}
    with open("planted_labels.csv", newline="") as f:
        for r in csv.DictReader(f):
            planted[r["transaction_id"]] = r["anomaly_type"]

    original = set()
    with open("ifms_transactions.csv", newline="") as f:
        for r in csv.DictReader(f):
            original.add(r["transaction_id"])

    rows = (
        db.session.query(Transaction.txn_reference)
        .join(FlaggedTransaction, FlaggedTransaction.transaction_id == Transaction.transaction_id)
        .all()
    )
    flagged = {r[0] for r in rows if r[0] in original}

    caught = [ref for ref in planted if ref in flagged]
    missed = [ref for ref in planted if ref not in flagged]
    false_flags = [ref for ref in flagged if ref not in planted]

    print(f"Planted anomalies caught: {len(caught)} of {len(planted)}")
    for kind in ("amount", "new_supplier", "timing"):
        total = sum(1 for k in planted.values() if k == kind)
        got = sum(1 for ref in caught if planted[ref] == kind)
        print(f"  {kind}: {got} of {total}")
    print(f"Missed: {missed if missed else 'none'}")
    print(f"Normal transactions flagged (false alarms): {len(false_flags)}")
    if flagged:
        print(f"Precision: {len(caught) / len(flagged):.0%} of flagged items were planted anomalies")