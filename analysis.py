from collections import defaultdict
from datetime import datetime
from statistics import mean, stdev
from sqlalchemy import and_, or_

from models import db, Officer, Transaction, Baseline, FlaggedTransaction, SystemSetting
from scoring import amount_score, supplier_score, time_slot, timing_score

# Fixed in code on purpose: an admin can move the threshold only inside this band
DEFAULT_THRESHOLD = 0.90
MIN_THRESHOLD = 0.70
MAX_THRESHOLD = 0.95
MIN_HISTORY = 20  # an officer is not scored until they have this many earlier transactions

# A flagged transaction in one of these states is kept out of the baseline
HELD_OUT = ("Open", "Under review", "Confirmed")


def combined_score(amount, supplier, timing):
    """The risk score is the strongest of the three warning signs."""
    return max(amount, supplier, timing)


def validate_threshold(value):
    """Used when an admin saves a new threshold. Raises ValueError if it is not allowed."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError("Threshold must be a number")
    if not (MIN_THRESHOLD <= value <= MAX_THRESHOLD):
        raise ValueError(
            f"Threshold must be between {MIN_THRESHOLD:.2f} and {MAX_THRESHOLD:.2f}"
        )
    return value


def clamp_threshold(value):
    """Safety net: even if the database value is changed directly, the engine stays in the band."""
    return min(max(float(value), MIN_THRESHOLD), MAX_THRESHOLD)


def current_threshold():
    setting = SystemSetting.query.first()
    if setting is None:
        return DEFAULT_THRESHOLD
    return clamp_threshold(setting.threshold)


def run_analysis(import_id=None):
    """Score transactions (all of them, or only those from one import), then update baselines.

    Each transaction is scored against the officer's EARLIER transactions only.
    """
    threshold = current_threshold()
    flag_status = {f.transaction_id: f.status for f in FlaggedTransaction.query.all()}
    summary = {"scored": 0, "flagged": 0, "not_enough_history": 0, "threshold": threshold}

    for officer in Officer.query.all():
        txns = (
            Transaction.query.filter_by(officer_id=officer.officer_id)
            .order_by(Transaction.txn_datetime, Transaction.transaction_id)
            .all()
        )
        amounts = []
        suppliers = defaultdict(int)
        slots = []

        for t in txns:
            amount = float(t.amount)
            slot = time_slot(t.txn_datetime)
            to_score = (import_id is None or t.import_id == import_id)
            status = flag_status.get(t.transaction_id)

            if to_score and status is None:
                if len(amounts) < MIN_HISTORY:
                    summary["not_enough_history"] += 1
                else:
                    a = amount_score(amount, mean(amounts), stdev(amounts))
                    s = supplier_score(suppliers[t.supplier_id])
                    ti = timing_score(slot, slots)
                    risk = combined_score(a, s, ti)
                    summary["scored"] += 1
                    if risk >= threshold:
                        db.session.add(FlaggedTransaction(
                            transaction_id=t.transaction_id,
                            risk_score=round(risk, 4),
                            amount_score=round(a, 4),
                            supplier_score=round(s, 4),
                            timing_score=round(ti, 4),
                            status="Open",
                        ))
                        status = "Open"
                        summary["flagged"] += 1

            # Update the history AFTER scoring, and keep held-out items out of it
            if status not in HELD_OUT:
                amounts.append(amount)
                suppliers[t.supplier_id] += 1
                slots.append(slot)

        # Latest baseline for this officer (one row per officer, updated in place)
        if len(amounts) >= 2:
            baseline = Baseline.query.filter_by(officer_id=officer.officer_id).first()
            if baseline is None:
                baseline = Baseline(officer_id=officer.officer_id)
                db.session.add(baseline)
            baseline.mean_amount = round(mean(amounts), 2)
            baseline.std_dev = round(stdev(amounts), 2)
            baseline.txn_count = len(amounts)
            baseline.computed_at = datetime.now()

    db.session.commit()
    return summary
def officer_context(txn):
    """The officer's usual pattern before this transaction, in plain numbers, for the review screen."""
    earlier = (
        Transaction.query.filter(Transaction.officer_id == txn.officer_id)
        .filter(or_(
            Transaction.txn_datetime < txn.txn_datetime,
            and_(Transaction.txn_datetime == txn.txn_datetime,
                 Transaction.transaction_id < txn.transaction_id),
        ))
        .all()
    )
    status_by_txn = {
        f.transaction_id: f.status
        for f in FlaggedTransaction.query.filter(
            FlaggedTransaction.transaction_id.in_([t.transaction_id for t in earlier])
        )
    }
    kept = [t for t in earlier if status_by_txn.get(t.transaction_id) not in HELD_OUT]

    amounts = [float(t.amount) for t in kept]
    slot = time_slot(txn.txn_datetime)
    slots = [time_slot(t.txn_datetime) for t in kept]
    context = {
        "history_count": len(kept),
        "mean": None,
        "sd": None,
        "z": None,
        "times_paid_before": sum(1 for t in kept if t.supplier_id == txn.supplier_id),
        "slot": slot,
        "same_slot_count": slots.count(slot),
        "slot_total": len(slots),
    }
    if len(amounts) >= 2:
        context["mean"] = mean(amounts)
        context["sd"] = stdev(amounts)
        if context["sd"] > 0:
            context["z"] = (float(txn.amount) - context["mean"]) / context["sd"]
    return context