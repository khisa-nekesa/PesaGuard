import argparse
import csv
import random
from datetime import datetime, timedelta

from sqlalchemy import func

import importer
from app import app
from models import db, Baseline, Officer, Supplier, Transaction

parser = argparse.ArgumentParser(description="Create a new batch of simulated transactions for a live demo")
parser.add_argument("--count", type=int, default=30, help="how many transactions (default 30)")
parser.add_argument("--seed", type=int, default=7, help="same seed gives the same batch (default 7)")
args = parser.parse_args()
random.seed(args.seed)

with app.app_context():
    baselines = {b.officer_id: b for b in Baseline.query.all()}
    officers = [o for o in Officer.query.order_by(Officer.officer_id).all() if o.officer_id in baselines]
    if len(officers) < 3:
        raise SystemExit("Run `python run_analysis.py` first, so the officers have baselines.")

    supplier_codes = {s.supplier_id: s.supplier_code for s in Supplier.query.all()}
    used = {}  # officer_id -> {supplier_id: how many times paid}
    for officer_id, supplier_id, n in (
        db.session.query(Transaction.officer_id, Transaction.supplier_id, func.count())
        .group_by(Transaction.officer_id, Transaction.supplier_id).all()
    ):
        used.setdefault(officer_id, {})[supplier_id] = n

    last_time = db.session.query(func.max(Transaction.txn_datetime)).scalar()
    refs = [r[0] for r in db.session.query(Transaction.txn_reference).all()]
    for path in importer.pending_files():            # also count batches that are waiting
        with open(path, newline="") as f:
            refs += [row.get("transaction_id", "") for row in csv.DictReader(f)]
    last_number = max((int(r[3:]) for r in refs if r.startswith("TXN") and r[3:].isdigit()), default=0)

    first_day = (last_time + timedelta(days=1)).replace(hour=0, minute=0, second=0)

    def work_time():
        while True:
            day = first_day + timedelta(days=random.randrange(0, 10))
            if day.weekday() < 5:
                return day.replace(hour=random.randint(8, 16), minute=random.randint(0, 59))

    def normal_amount(officer):
        b = baselines[officer.officer_id]
        return round(max(1000.0, random.gauss(float(b.mean_amount), float(b.std_dev))), 2)

    def usual_supplier(officer):
        habit = [s for s, n in used[officer.officer_id].items() if n >= 3]
        return supplier_codes[random.choice(habit)]

    rows = []  # (datetime, officer code, supplier code, amount, planted type)
    amount_officer, supplier_officer, timing_officer = random.sample(officers, 3)

    b = baselines[amount_officer.officer_id]
    rows.append((work_time(), amount_officer.officer_code, usual_supplier(amount_officer),
                 round(float(b.mean_amount) + 6 * float(b.std_dev), 2), "amount"))

    never_paid = [code for sid, code in supplier_codes.items() if sid not in used[supplier_officer.officer_id]]
    rows.append((work_time(), supplier_officer.officer_code, random.choice(never_paid),
                 normal_amount(supplier_officer), "new_supplier"))

    odd = work_time().replace(hour=random.randint(2, 4), minute=random.randint(0, 59))
    rows.append((odd, timing_officer.officer_code, usual_supplier(timing_officer),
                 normal_amount(timing_officer), "timing"))

    for _ in range(max(0, args.count - 3)):
        officer = random.choice(officers)
        rows.append((work_time(), officer.officer_code, usual_supplier(officer), normal_amount(officer), ""))

    rows.sort(key=lambda r: r[0])   # sort by time first, then number them, so the numbering gives nothing away

    importer.INCOMING_DIR.mkdir(exist_ok=True)
    path = importer.INCOMING_DIR / f"ifms_batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    names = {o.officer_code: o.name for o in officers}
    with open(path, "w", newline="") as f, open("batch_labels.csv", "w", newline="") as labels:
        writer, label_writer = csv.writer(f), csv.writer(labels)
        writer.writerow(importer.EXPECTED_HEADER)
        label_writer.writerow(["transaction_id", "anomaly_type"])
        planted = []
        for i, (when, officer_code, supplier_code, amount, kind) in enumerate(rows, start=last_number + 1):
            ref = f"TXN{i:05d}"
            writer.writerow([ref, officer_code, supplier_code, amount, when.strftime("%Y-%m-%d %H:%M:%S")])
            if kind:
                label_writer.writerow([ref, kind])
                planted.append((ref, kind, names[officer_code]))

    print(f"Created {path.name} with {len(rows)} transactions in the incoming folder.")
    print("Planted (saved in batch_labels.csv), these should be flagged after the import:")
    for ref, kind, name in planted:
        print(f"  {ref}  {kind:<13} {name}")