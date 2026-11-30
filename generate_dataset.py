import csv
import random
from datetime import datetime, timedelta

random.seed(42)  # same data every run, so your results are repeatable

START = datetime(2026, 7, 1)
DAYS = 90
SUPPLIER_POOL = [f"SUP{n:03d}" for n in range(1, 31)]

# Each officer gets a habit
officers = {}
for n in range(1, 9):
    mean = random.randint(20, 200) * 1000
    officers[f"OFF{n:03d}"] = {
        "mean": mean,
        "sd": mean * 0.08,
        "suppliers": random.sample(SUPPLIER_POOL, 5),
    }

# Names for the dashboard (fixed lists, invented people and companies)
OFFICER_INFO = {
    "OFF001": ("Wanjiru Kamau", "Finance"),
    "OFF002": ("Otieno Odhiambo", "Procurement"),
    "OFF003": ("Achieng Omondi", "Accounts"),
    "OFF004": ("Kiprono Koech", "Health Services"),
    "OFF005": ("Mwende Mutua", "Roads and Public Works"),
    "OFF006": ("Naliaka Wekesa", "Education"),
    "OFF007": ("Hassan Abdi", "Water and Sanitation"),
    "OFF008": ("Njeri Mwangi", "Agriculture"),
}

SUPPLIER_NAMES = [
    "Mara Stationers Ltd", "Savanna Medical Supplies", "Jitegemea Hardware",
    "Rift Valley Fuel Traders", "Lakeview ICT Solutions", "Kilimani Office Furniture",
    "Tausi Cleaning Services", "Baraka Building Materials", "Pwani Catering Services",
    "Highland Water Works", "Umoja Printing Press", "Nyota Security Services",
    "Twiga Agrovet Supplies", "Safari Motor Spares", "Kijani Seeds and Fertiliser",
    "Amani Uniforms Ltd", "Simba Electrical Contractors", "Mto Roads Aggregates",
    "Zawadi Laboratory Supplies", "Daraja Engineering Works", "Maisha Pharmaceuticals",
    "Bahari Fisheries Equipment", "Mlima Textbooks Ltd", "Chemchemi Pumps Ltd",
    "Upepo Solar Systems", "Neema Medical Equipment", "Soko Wholesalers",
    "Ujenzi Plumbing Supplies", "Karibu Conference Services", "Tegemeo Computer Centre",
]
SUPPLIER_INFO = dict(zip(SUPPLIER_POOL, SUPPLIER_NAMES))

def work_time(day_from, day_to):
    """A weekday, between 08:00 and 16:59."""
    while True:
        d = START + timedelta(days=random.randrange(day_from, day_to))
        if d.weekday() < 5:
            break
    return d.replace(hour=random.randint(8, 16), minute=random.randint(0, 59))

def odd_time(day_from, day_to):
    """2 to 4 a.m. on any day, or a Sunday during the day."""
    d = START + timedelta(days=random.randrange(day_from, day_to))
    if random.random() < 0.5:
        return d.replace(hour=random.randint(2, 4), minute=random.randint(0, 59))
    while d.weekday() != 6:  # move forward to a Sunday
        d += timedelta(days=1)
    return d.replace(hour=random.randint(8, 16), minute=random.randint(0, 59))

def normal_amount(o):
    return round(max(1000, random.gauss(o["mean"], o["sd"])), 2)

rows = []  # (datetime, officer, supplier, amount, anomaly_type)

# Normal behaviour: 60 payments per officer
for oid, o in officers.items():
    for _ in range(60):
        rows.append((work_time(0, DAYS), oid, random.choice(o["suppliers"]),
                     normal_amount(o), ""))

# Planted anomalies in the last 20 days (days 70 to 89)
ids = list(officers)
for _ in range(4):
    oid = random.choice(ids); o = officers[oid]
    amt = round(o["mean"] + random.uniform(5, 7) * o["sd"], 2)
    rows.append((work_time(70, 90), oid, random.choice(o["suppliers"]), amt, "amount"))

for _ in range(4):
    oid = random.choice(ids); o = officers[oid]
    new_sup = random.choice([s for s in SUPPLIER_POOL if s not in o["suppliers"]])
    rows.append((work_time(70, 90), oid, new_sup, normal_amount(o), "new_supplier"))

for _ in range(4):
    oid = random.choice(ids); o = officers[oid]
    rows.append((odd_time(70, 90), oid, random.choice(o["suppliers"]),
                 normal_amount(o), "timing"))

# Sort by time, THEN assign IDs, so the ID order gives nothing away
rows.sort(key=lambda r: r[0])

with open("ifms_transactions.csv", "w", newline="") as f1, \
     open("planted_labels.csv", "w", newline="") as f2:
    w1, w2 = csv.writer(f1), csv.writer(f2)
    w1.writerow(["transaction_id", "officer_id", "supplier_id", "amount", "transaction_datetime"])
    w2.writerow(["transaction_id", "anomaly_type"])
    for i, (dt, oid, sid, amt, kind) in enumerate(rows, start=1):
        tid = f"TXN{i:05d}"
        w1.writerow([tid, oid, sid, amt, dt.strftime("%Y-%m-%d %H:%M:%S")])
        if kind:
            w2.writerow([tid, kind])

with open("officers.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["officer_code", "name", "department"])
    for code, (name, dept) in OFFICER_INFO.items():
        w.writerow([code, name, dept])

with open("suppliers.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["supplier_code", "name"])
    for code, name in SUPPLIER_INFO.items():
        w.writerow([code, name])

print(f"Done: {len(rows)} transactions, {sum(1 for r in rows if r[4])} planted anomalies")