import hmac
import secrets
import time
from functools import wraps

import bcrypt
from flask import abort, g, redirect, session, url_for

MIN_PASSWORD_LENGTH = 10
MAX_ATTEMPTS = 5            # failed logins allowed ...
LOCK_WINDOW_SECONDS = 600   # ... within this many seconds (10 minutes)

# Failed login times per username. Kept in memory, so it resets when the app restarts.
_failed = {}

# A real bcrypt hash, so an unknown username takes as long to check as a known one
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


def hash_password(plain):
    if len(plain) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    data = plain.encode("utf-8")
    if len(data) > 72:  # bcrypt only reads the first 72 bytes
        raise ValueError("Password must be 72 bytes or fewer")
    return bcrypt.hashpw(data, bcrypt.gensalt()).decode("utf-8")


def check_password(plain, stored_hash):
    data = plain.encode("utf-8")[:72]
    if stored_hash is None:  # unknown user: do the same work, then say no
        bcrypt.checkpw(data, _DUMMY_HASH)
        return False
    return bcrypt.checkpw(data, stored_hash.encode("utf-8"))


def is_locked(username):
    now = time.time()
    recent = [t for t in _failed.get(username, []) if now - t < LOCK_WINDOW_SECONDS]
    _failed[username] = recent
    return len(recent) >= MAX_ATTEMPTS


def record_failure(username):
    _failed.setdefault(username, []).append(time.time())


def clear_failures(username):
    _failed.pop(username, None)


def reset_throttle():
    _failed.clear()


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def csrf_is_valid(sent):
    expected = session.get("_csrf", "")
    return bool(sent) and bool(expected) and hmac.compare_digest(sent, expected)


def role_required(*roles):
    """Allow a page only for the given roles. The role comes from the database, not the cookie."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            if g.user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def password_stamp(stored_hash):
    """A short marker of the current password. A session is only valid while its marker still matches,
    so changing or resetting a password ends every other session of that account."""
    return hmac.new(b"password-stamp", stored_hash.encode("utf-8"), "sha256").hexdigest()[:16]