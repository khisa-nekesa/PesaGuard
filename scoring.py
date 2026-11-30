def amount_score(amount, mean, sd):
    if sd == 0:
        return 0.0
    z = (amount - mean) / sd
    return min(abs(z) / 3, 1.0)


def supplier_score(times_paid_before):
    return 1.0 / (1 + times_paid_before)
def time_slot(dt):
    if dt.weekday() < 5 and 8 <= dt.hour < 17:
        return "work"
    return "off"


def timing_score(slot, past_slots):
    if not past_slots:
        return 0.0
    same = past_slots.count(slot)
    return 1 - same / len(past_slots)