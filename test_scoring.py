from scoring import amount_score, supplier_score

print(amount_score(80000, 50000, 5000))
print(amount_score(20000, 50000, 5000))
print(amount_score(51500, 50000, 5000))
print(supplier_score(0))
print(supplier_score(3))
print(time_slot(datetime(2026, 7, 6, 14, 23)))   # a Monday afternoon
print(time_slot(datetime(2026, 7, 5, 3, 10)))    # a Sunday at 3 a.m.
print(timing_score("off", ["work"] * 60))
print(timing_score("work", ["work"] * 60))