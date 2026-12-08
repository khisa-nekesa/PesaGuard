import re

import audit
import auth
from app import app
from models import db, AuditLogEntry, User

PASSWORD = "Test-password-123"
NEW_PASSWORD = "Another-password-456"
failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


def token(client, path="/"):
    html = client.get(path, follow_redirects=True).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(username, password=PASSWORD):
    client = app.test_client()
    page = client.get("/login").get_data(as_text=True)
    t = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/login", data={"username": username, "password": password, "csrf_token": t})
    return client


def can_open(client, path):
    return client.get(path).status_code == 200


def post(client, path, **data):
    return client.post(path, data={**data, "csrf_token": token(client)}, follow_redirects=True)


def entries_since(start_id, action=None):
    query = AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id)
    if action:
        query = query.filter(AuditLogEntry.action == action)
    return query.order_by(AuditLogEntry.log_id).all()


def uid(name):
    return User.query.filter_by(username=name).first().user_id


app.config["TESTING"] = True
with app.app_context():
    start_id = db.session.query(db.func.max(AuditLogEntry.log_id)).scalar() or 0
    User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
    for name, role in (("t_sa", "super_admin"), ("t_proc", "process_admin"), ("t_aud", "auditor"), ("t_pw", "auditor")):
        db.session.add(User(username=name, email=f"{name}@test.local",
                            password_hash=auth.hash_password(PASSWORD), role=role))
    db.session.commit()
    auth.reset_throttle()

    try:
        # ---- who may enter
        anon = app.test_client()
        check("accounts page redirects when not signed in", anon.get("/super-admin").status_code == 302)
        check("audit page redirects when not signed in", anon.get("/super-admin/audit").status_code == 302)
        for role_name in ("t_aud", "t_proc"):
            c = sign_in(role_name)
            t = token(c)
            check(f"{role_name} cannot open the accounts or audit pages",
                  c.get("/super-admin").status_code == 403 and c.get("/super-admin/audit").status_code == 403)
            r = c.post("/super-admin/users", data={"username": "t_x", "email": "t_x@test.local", "role": "auditor",
                                                  "password": PASSWORD, "csrf_token": t})
            check(f"{role_name} cannot create an account", r.status_code == 403)
            r = c.post("/super-admin/audit/verify", data={"csrf_token": t})
            check(f"{role_name} cannot run the chain check", r.status_code == 403)

        sa = sign_in("t_sa")
        page = sa.get("/super-admin").get_data(as_text=True)
        check("super admin sees the account list", "t_aud" in page and "Create an account" in page)

        # ---- create
        r = post(sa, "/super-admin/users", username="t_newaud", email="t_newaud@test.local", role="auditor", password=PASSWORD)
        created = User.query.filter_by(username="t_newaud").first()
        check("creating an account works", created is not None and created.role == "auditor" and b"created" in r.data)
        check("the creation is in the audit log",
              any(e.reason == "role: auditor" and e.target_id == str(created.user_id) for e in entries_since(start_id, "user_created")))
        new_client = sign_in("t_newaud")
        check("the new account must first choose its own password",
              created.must_change_password is True
              and new_client.get("/auditor").headers.get("Location", "").endswith("/account/password"))
        created.must_change_password = False   # the rest of this script needs a normal account
        db.session.commit()
        check("the new account can sign in and open its own page, but not another role's",
              can_open(new_client, "/auditor") and new_client.get("/process-admin").status_code == 403)
        check("the password is stored hashed, not as typed", created.password_hash != PASSWORD and created.password_hash.startswith("$2"))

        refusals = [
            ("a duplicate username", dict(username="t_aud", email="t_other@test.local", role="auditor", password=PASSWORD), b"already taken"),
            ("a duplicate email", dict(username="t_other", email="t_aud@test.local", role="auditor", password=PASSWORD), b"already in use"),
            ("a username with a space", dict(username="bad name", email="t_o1@test.local", role="auditor", password=PASSWORD), b"A username must be"),
            ("a username that is too short", dict(username="ab", email="t_o2@test.local", role="auditor", password=PASSWORD), b"A username must be"),
            ("an invalid email", dict(username="t_o3", email="not-an-email", role="auditor", password=PASSWORD), b"valid email"),
            ("a short password", dict(username="t_o4", email="t_o4@test.local", role="auditor", password="short"), b"at least 10"),
            ("an unknown role", dict(username="t_o5", email="t_o5@test.local", role="root", password=PASSWORD), b"choose a role"),
        ]
        for label, fields, expected in refusals:
            r = post(sa, "/super-admin/users", **fields)
            check(f"creating with {label} is refused", expected in r.data)
        check("none of the refused accounts exist",
              User.query.filter(User.username.in_(["t_other", "bad name", "ab", "t_o3", "t_o4", "t_o5"])).count() == 0)

        # ---- rename
        target = uid("t_newaud")
        r = post(sa, f"/super-admin/users/{target}/rename", username="t_renamed")
        check("renaming works", User.query.filter_by(username="t_renamed").first() is not None and b"Renamed" in r.data)
        check("the rename is in the audit log",
              any(e.reason == "t_newaud to t_renamed" for e in entries_since(start_id, "user_renamed")))
        check("the old username no longer signs in", not can_open(sign_in("t_newaud"), "/auditor"))
        check("the new username signs in", can_open(sign_in("t_renamed"), "/auditor"))
        r = post(sa, f"/super-admin/users/{target}/rename", username="t_aud")
        check("renaming to a name that is taken is refused", b"already taken" in r.data)
        r = post(sa, f"/super-admin/users/{target}/rename", username="Bad Name!")
        check("renaming to an invalid name is refused", b"A username must be" in r.data)
        r = post(sa, f"/super-admin/users/{target}/rename", username="t_renamed")
        check("renaming to the same name is refused", b"already the username" in r.data)

        # ---- deactivate and reactivate
        open_session = sign_in("t_renamed")
        check("the account has an open session before deactivation", can_open(open_session, "/auditor"))
        r = post(sa, f"/super-admin/users/{target}/status", action="deactivate", reason="short")
        check("deactivating without a proper reason is refused", b"Please write a reason" in r.data and db.session.get(User, target).is_active)
        r = post(sa, f"/super-admin/users/{target}/status", action="deactivate", reason="<b>left the organisation</b> last week")
        check("deactivating works", not db.session.get(User, target).is_active)
        check("an open session of that account ends at once", open_session.get("/auditor").status_code == 302)
        check("a deactivated account cannot sign in", not can_open(sign_in("t_renamed"), "/auditor"))
        r = post(sa, f"/super-admin/users/{target}/status", action="deactivate", reason="trying to do it a second time")
        check("deactivating an inactive account is refused", b"already inactive" in r.data)
        r = post(sa, f"/super-admin/users/{uid('t_sa')}/status", action="deactivate", reason="trying to lock myself out")
        check("an admin cannot deactivate their own account", b"cannot deactivate your own" in r.data and db.session.get(User, uid("t_sa")).is_active)
        r = post(sa, f"/super-admin/users/{target}/status", action="reactivate", reason="returned after approved leave")
        check("reactivating works and the account can sign in again",
              db.session.get(User, target).is_active and can_open(sign_in("t_renamed"), "/auditor"))
        r = post(sa, f"/super-admin/users/{target}/status", action="explode", reason="not a real action here")
        check("an unknown status action is rejected", r.status_code == 400)

        # ---- reset someone else's password
        victim = sign_in("t_renamed")
        r = post(sa, f"/super-admin/users/{target}/password", new_password=NEW_PASSWORD, reason="forgot their password")
        check("resetting a password works", b"Password reset" in r.data)
        check("their open session ended at once", victim.get("/auditor").status_code == 302)
        check("the old password no longer works", not can_open(sign_in("t_renamed", PASSWORD), "/auditor"))
        forced = sign_in("t_renamed", NEW_PASSWORD)
        check("a reset account is sent to choose its own password", forced.get("/auditor").headers.get("Location", "").endswith("/account/password"))
        User.query.filter_by(username="t_renamed").first().must_change_password = False
        db.session.commit()
        check("the new password works", can_open(sign_in("t_renamed", NEW_PASSWORD), "/auditor"))
        check("the reset is in the audit log", len(entries_since(start_id, "password_reset")) == 1)
        r = post(sa, f"/super-admin/users/{target}/password", new_password="short", reason="a valid reason is given")
        check("a short new password is refused", b"at least 10" in r.data)
        r = post(sa, f"/super-admin/users/{uid('t_sa')}/password", new_password=NEW_PASSWORD, reason="resetting my own password")
        check("an admin cannot reset their own password through the list", b"Change password" in r.data)
        check("the manage page loads", can_open(sa, f"/super-admin/users/{target}") and sa.get("/super-admin/users/999999").status_code == 404)

        # ---- change own password
        pw_a, pw_b = sign_in("t_pw"), sign_in("t_pw")
        r = post(pw_a, "/account/password", current_password="wrong-password-1", new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD)
        check("a wrong current password is refused", b"current password is not correct" in r.data)
        r = post(pw_a, "/account/password", current_password=PASSWORD, new_password=NEW_PASSWORD, confirm_password="different-one-123")
        check("a mismatch between the new passwords is refused", b"do not match" in r.data)
        r = post(pw_a, "/account/password", current_password=PASSWORD, new_password=PASSWORD, confirm_password=PASSWORD)
        check("reusing the same password is refused", b"must be different" in r.data)
        r = post(pw_a, "/account/password", current_password=PASSWORD, new_password="short", confirm_password="short")
        check("a short new password is refused", b"at least 10" in r.data)
        r = post(pw_a, "/account/password", current_password=PASSWORD, new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD)
        check("changing the password works and keeps this session", can_open(pw_a, "/auditor"))
        check("the user's other session ended", pw_b.get("/auditor").status_code == 302)
        check("the old password no longer signs in", not can_open(sign_in("t_pw", PASSWORD), "/auditor"))
        check("the new password signs in", can_open(sign_in("t_pw", NEW_PASSWORD), "/auditor"))
        check("the change is in the audit log", len(entries_since(start_id, "password_changed")) == 1)
        auth.reset_throttle()
        for _ in range(auth.MAX_ATTEMPTS):
            post(pw_a, "/account/password", current_password="wrong-password-1", new_password=PASSWORD, confirm_password=PASSWORD)
        r = post(pw_a, "/account/password", current_password=NEW_PASSWORD, new_password=PASSWORD, confirm_password=PASSWORD)
        check("repeated wrong current passwords lock the change form", b"Too many failed attempts" in r.data)
        auth.reset_throttle()

        # ---- audit log page and chain check
        page = sa.get("/super-admin/audit").get_data(as_text=True)
        check("the audit page lists entries and shows the latest fingerprint",
              "user created" in page and "Latest entry" in page)
        check("typed text in a reason is shown safely", "<b>left the organisation</b>" not in page and "&lt;b&gt;" in page)
        page = sa.get("/super-admin/audit?action=user_created").get_data(as_text=True)
        check("filtering by action works", "<td>user created</td>" in page and "<td>password reset</td>" not in page)
        r = post(sa, "/super-admin/audit/verify", anchor="")
        check("the chain check passes on an untouched log", b"Chain verified" in r.data)
        early = entries_since(start_id, "user_created")[0]
        r = post(sa, "/super-admin/audit/verify", anchor=early.entry_hash[:12])
        check("a fingerprint written down earlier is found, with the number of entries since",
              b"matches entry #" + str(early.log_id).encode() in r.data)
        r = post(sa, "/super-admin/audit/verify", anchor="abcdef123456")
        check("a fingerprint that is not in the log is reported", b"not in the log" in r.data)

        victim_entry = entries_since(start_id, "user_renamed")[0]
        original_reason = victim_entry.reason
        victim_entry.reason = "something else entirely"
        db.session.commit()
        r = post(sa, "/super-admin/audit/verify")
        check("tampering with an entry is reported with its number",
              b"Chain BROKEN" in r.data and f"#{victim_entry.log_id}".encode() in r.data)
        victim_entry.reason = original_reason
        db.session.commit()
        check("after restoring the entry the chain verifies again", b"Chain verified" in post(sa, "/super-admin/audit/verify").data)

        # the honest limit: removing the newest entry is only caught by a fingerprint written down earlier
        head = AuditLogEntry.query.order_by(AuditLogEntry.log_id.desc()).first()
        written = head.entry_hash[:12]
        db.session.delete(head)
        db.session.commit()
        r = post(sa, "/super-admin/audit/verify", anchor=written)
        check("removing the newest entry: the chain alone still verifies, but the written-down fingerprint exposes it",
              b"Chain verified" in r.data and b"not in the log" in r.data)
    finally:
        db.session.rollback()
        AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id).delete(synchronize_session=False)
        User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
        db.session.commit()
        auth.reset_throttle()

    check("the real log is back as it was and verifies", audit.verify_chain()["ok"])

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed")