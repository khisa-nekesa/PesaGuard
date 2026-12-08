import re
import uuid

import auth
from app import app
from models import db, User

PASSWORD = "Temp-password-123"
OWN = "My-own-password-456"
RUN = uuid.uuid4().hex[:6]
NEW_NAME = f"t_fc_new_{RUN}"
OK_NAME = f"t_fc_ok_{RUN}"
failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


def token(client, path="/login"):
    html = client.get(path, follow_redirects=True).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(username, password):
    client = app.test_client()
    client.post("/login", data={"username": username, "password": password, "csrf_token": token(client)})
    return client


def goes_to_change_page(client, path):
    r = client.get(path)
    return r.status_code == 302 and r.headers.get("Location", "").endswith("/account/password")


app.config["TESTING"] = True
with app.app_context():
    # Accounts are never deleted (the audit log refers to them), so each run
    # uses fresh usernames and deactivates them at the end.
    db.session.add(User(username=NEW_NAME, email=f"{NEW_NAME}@test.local", role="auditor",
                        password_hash=auth.hash_password(PASSWORD), must_change_password=True))
    db.session.add(User(username=OK_NAME, email=f"{OK_NAME}@test.local", role="auditor",
                        password_hash=auth.hash_password(PASSWORD)))
    db.session.commit()
    auth.reset_throttle()
    try:
        fresh = User.query.filter_by(username=OK_NAME).first()
        check("an ordinary account does not have to change its password", fresh.must_change_password is False)
        normal = sign_in(OK_NAME, PASSWORD)
        check("an ordinary account opens its page", normal.get("/auditor").status_code == 200)

        c = sign_in(NEW_NAME, PASSWORD)
        check("a temporary password sends the user to the change page", goes_to_change_page(c, "/auditor"))
        check("the home page also sends them there", goes_to_change_page(c, "/"))
        check("other roles' pages are still not reachable", goes_to_change_page(c, "/super-admin"))
        check("the change page itself opens", c.get("/account/password").status_code == 200)
        r = c.post("/account/password", data={"current_password": PASSWORD, "new_password": PASSWORD,
                   "confirm_password": PASSWORD, "csrf_token": token(c, "/account/password")}, follow_redirects=True)
        check("reusing the temporary password is refused", b"must be different" in r.data)
        check("the requirement stays after a refused change", goes_to_change_page(c, "/auditor"))
        r = c.post("/logout", data={"csrf_token": token(c, "/account/password")})
        check("they can still log out", r.status_code == 302)

        c = sign_in(NEW_NAME, PASSWORD)
        c.post("/account/password", data={"current_password": PASSWORD, "new_password": OWN,
               "confirm_password": OWN, "csrf_token": token(c, "/account/password")}, follow_redirects=True)
        check("choosing their own password opens their page", c.get("/auditor").status_code == 200)
        check("the requirement is cleared in the database",
              User.query.filter_by(username=NEW_NAME).first().must_change_password is False)
        check("the temporary password no longer works", sign_in(NEW_NAME, PASSWORD).get("/auditor").status_code == 302)
        check("their own password works", sign_in(NEW_NAME, OWN).get("/auditor").status_code == 200)
    finally:
        # Deactivate, never delete: the audit log refers to these accounts.
        User.query.filter(User.username.in_([NEW_NAME, OK_NAME])).update(
            {"is_active": False}, synchronize_session=False)
        db.session.commit()
        auth.reset_throttle()

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed: " + "; ".join(failures))