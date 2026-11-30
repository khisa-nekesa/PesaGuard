import hashlib
import json

import audit
from app import app
from models import db, User, AuditLogEntry

failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


with app.app_context():
    start_id = db.session.query(db.func.max(AuditLogEntry.log_id)).scalar() or 0
    User.query.filter_by(username="t_audit").delete()
    user = User(username="t_audit", email="t_audit@test.local", password_hash="x", role="auditor")
    db.session.add(user)
    db.session.commit()

    try:
        check("the existing log (if any) is intact before the test", audit.verify_chain()["ok"])

        first = audit.log_action(user.user_id, "dismiss_flag", "flag", 11, "duplicate payment, checked")
        second = audit.log_action(user.user_id, "confirm_flag", "flag", 12, "no invoice found")
        third = audit.log_action(user.user_id, "change_threshold", "setting", 1, "0.90 to 0.85")
        db.session.commit()
        check("each entry links to the one before it",
              second.prev_hash == first.entry_hash and third.prev_hash == second.entry_hash)
        check("a log with three new entries verifies", audit.verify_chain()["ok"])

        original = second.reason
        second.reason = "nothing found, dismissed"
        db.session.commit()
        result = audit.verify_chain()
        check("changing a reason is detected, and the entry is named",
              (not result["ok"]) and result["bad_log_id"] == second.log_id)
        second.reason = original
        db.session.commit()
        check("putting the original back makes the log valid again", audit.verify_chain()["ok"])

        # An attacker with database access rewrites an entry and recomputes the fingerprints
        # with plain SHA-256, because they do not have the secret audit key
        second.reason = "nothing found, dismissed"
        payload = json.dumps(
            [second.prev_hash, second.user_id, second.action, second.target_type, second.target_id,
             second.reason, second.created_at.strftime("%Y-%m-%d %H:%M:%S")], separators=(",", ":"))
        second.entry_hash = hashlib.sha256(payload.encode()).hexdigest()
        db.session.commit()
        check("rewriting an entry and recomputing the fingerprint without the key is still detected",
              not audit.verify_chain()["ok"])

        db.session.delete(second)
        db.session.commit()
        result = audit.verify_chain()
        check("deleting an entry from the middle breaks the chain",
              (not result["ok"]) and "chain link broken" in result["problem"])
    finally:
        db.session.rollback()
        AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id).delete()
        User.query.filter_by(username="t_audit").delete()
        db.session.commit()

    check("after cleanup the log is back to its original, valid state", audit.verify_chain()["ok"])

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed")