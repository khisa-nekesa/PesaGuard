import hashlib
import hmac
import json
import os
from datetime import datetime

from models import db, AuditLogEntry

GENESIS_HASH = "0" * 64  # the "previous hash" of the very first entry


def _key():
    key = os.environ.get("AUDIT_KEY")
    if not key:
        raise RuntimeError("AUDIT_KEY is missing from the .env file")
    return key.encode("utf-8")


def _entry_hash(prev_hash, user_id, action, target_type, target_id, reason, created_at):
    """A keyed fingerprint (HMAC-SHA256) of the entry together with the previous entry's fingerprint."""
    payload = json.dumps(
        [prev_hash, user_id, action, target_type, str(target_id), reason or "",
         created_at.strftime("%Y-%m-%d %H:%M:%S")],
        separators=(",", ":"),
    )
    return hmac.new(_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def log_action(user_id, action, target_type, target_id, reason=None):
    """Add one entry to the audit log. The caller commits, so the entry and the action it records
    are saved together or not at all."""
    last = (
        db.session.query(AuditLogEntry)
        .order_by(AuditLogEntry.log_id.desc())
        .with_for_update()   # stops two simultaneous writers from both chaining to the same entry
        .first()
    )
    prev_hash = last.entry_hash if last else GENESIS_HASH
    created_at = datetime.now().replace(microsecond=0)
    entry = AuditLogEntry(
        user_id=user_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        reason=reason,
        created_at=created_at,
        prev_hash=prev_hash,
        entry_hash=_entry_hash(prev_hash, user_id, action, target_type, target_id, reason, created_at),
    )
    db.session.add(entry)
    db.session.flush()
    return entry


def verify_chain():
    """Walk the whole log from the start and check every link and every fingerprint."""
    entries = AuditLogEntry.query.order_by(AuditLogEntry.log_id).all()
    expected_prev = GENESIS_HASH
    for position, e in enumerate(entries):
        if e.prev_hash != expected_prev:
            return {"ok": False, "checked": position, "bad_log_id": e.log_id,
                    "problem": "chain link broken: an entry before this one was removed or changed"}
        recomputed = _entry_hash(e.prev_hash, e.user_id, e.action, e.target_type,
                                 e.target_id, e.reason, e.created_at)
        if not hmac.compare_digest(recomputed, e.entry_hash):
            return {"ok": False, "checked": position, "bad_log_id": e.log_id,
                    "problem": "this entry was altered"}
        expected_prev = e.entry_hash
    return {"ok": True, "checked": len(entries), "head_hash": expected_prev}


def find_fingerprint(prefix):
    """Where does a fingerprint that was written down earlier appear in the log?
    Returns (log_id, entries_added_since) or None if it is not in the log."""
    prefix = prefix.strip().lower()
    if len(prefix) < 10 or any(c not in "0123456789abcdef" for c in prefix):
        return None
    entry = AuditLogEntry.query.filter(AuditLogEntry.entry_hash.like(prefix + "%")).first()
    if entry is None:
        return None
    after = AuditLogEntry.query.filter(AuditLogEntry.log_id > entry.log_id).count()
    return entry.log_id, after