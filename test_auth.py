import re

import auth
from app import app
from models import db, User, AuditLogEntry

PASSWORD = "Test-password-123"
TEST_USERS = [
    ("t_super", "super_admin", True),
    ("t_process", "process_admin", True),
    ("t_auditor", "auditor", True),
    ("t_inactive", "auditor", False),
]
failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


def token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, username, password):
    return client.post("/login", data={
        "username": username, "password": password, "csrf_token": token(client),
    })


def remove_test_users(start_id=None):
    # The audit log keeps the entries of every account, so remove what this test added first
    if start_id is not None:
        AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id).delete(synchronize_session=False)
    User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
    db.session.commit()


app.config["TESTING"] = True
with app.app_context():
    start_id = db.session.query(db.func.max(AuditLogEntry.log_id)).scalar() or 0
    remove_test_users()
    for username, role, active in TEST_USERS:
        db.session.add(User(username=username, email=f"{username}@test.local",
                            password_hash=auth.hash_password(PASSWORD), role=role, is_active=active))
    db.session.commit()
    auth.reset_throttle()

    try:
        c = app.test_client()
        check("login page loads", c.get("/login").status_code == 200)
        check("form without CSRF token is rejected",
              c.post("/login", data={"username": "t_auditor", "password": PASSWORD}).status_code == 400)
        check("protected page redirects when not signed in", c.get("/auditor").status_code == 302)

        r = login(c, "t_auditor", "wrong-password-1")
        check("wrong password gives the generic message", b"Invalid username or password" in r.data)
        r = login(c, "nobody", PASSWORD)
        check("unknown user gives the same message", b"Invalid username or password" in r.data)
        check("still not signed in after failures", c.get("/auditor").status_code == 302)

        r = login(c, "t_auditor", PASSWORD)
        check("correct login redirects", r.status_code == 302)
        check("auditor can open the auditor page", c.get("/auditor").status_code == 200)
        check("auditor is blocked from the process admin page", c.get("/process-admin").status_code == 403)
        check("auditor is blocked from the super admin page", c.get("/super-admin").status_code == 403)

        logged = [e.action for e in AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id)
                  .order_by(AuditLogEntry.log_id).all()]
        check("failed and successful logins are written to the audit log",
              "login_failed" in logged and "login" in logged)
        tok = token(c, "/auditor")
        c.post("/logout", data={"csrf_token": tok})
        check("after logout the auditor page is closed", c.get("/auditor").status_code == 302)

        c2 = app.test_client()
        login(c2, "t_process", PASSWORD)
        check("process admin can open the process admin page", c2.get("/process-admin").status_code == 200)
        check("process admin is blocked from the auditor page", c2.get("/auditor").status_code == 403)

        c3 = app.test_client()
        login(c3, "t_super", PASSWORD)
        check("super admin can open the super admin page", c3.get("/super-admin").status_code == 200)

        c4 = app.test_client()
        r = login(c4, "t_inactive", PASSWORD)
        check("inactive account cannot sign in", r.status_code == 200 and c4.get("/auditor").status_code == 302)

        c5 = app.test_client()
        login(c5, "t_auditor", PASSWORD)
        check("session works before deactivation", c5.get("/auditor").status_code == 200)
        User.query.filter_by(username="t_auditor").update({"is_active": False})
        db.session.commit()
        check("deactivating an account closes its open session at once", c5.get("/auditor").status_code == 302)
        User.query.filter_by(username="t_auditor").update({"is_active": True})
        db.session.commit()

        auth.reset_throttle()
        c6 = app.test_client()
        for _ in range(auth.MAX_ATTEMPTS):
            login(c6, "t_super", "wrong-password-1")
        r = login(c6, "t_super", PASSWORD)
        check("account is locked after repeated failures, even with the right password",
              b"Too many failed attempts" in r.data and c6.get("/super-admin").status_code == 302)
    finally:
        auth.reset_throttle()
        db.session.rollback()
        remove_test_users(start_id)

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed")