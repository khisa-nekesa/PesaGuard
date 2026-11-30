import re

import audit
import auth
from app import app
from models import db, User, AuditLogEntry, FlaggedTransaction, Officer, Transaction

PASSWORD = "Test-password-123"
failures = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures.append(name)


def token(client, path):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(username):
    client = app.test_client()
    page = client.get("/login").get_data(as_text=True)
    t = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/login", data={"username": username, "password": PASSWORD, "csrf_token": t})
    return client


def decide(client, flag_id, decision, reason):
    t = token(client, f"/auditor/flags/{flag_id}")
    return client.post(f"/auditor/flags/{flag_id}/decision",
                       data={"decision": decision, "reason": reason, "csrf_token": t},
                       follow_redirects=True)


app.config["TESTING"] = True
with app.app_context():
    start_id = db.session.query(db.func.max(AuditLogEntry.log_id)).scalar() or 0
    User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
    for name, role in (("t_aud", "auditor"), ("t_proc", "process_admin")):
        db.session.add(User(username=name, email=f"{name}@test.local",
                            password_hash=auth.hash_password(PASSWORD), role=role))
    db.session.commit()
    auth.reset_throttle()

    flags = FlaggedTransaction.query.filter_by(status="Open").order_by(FlaggedTransaction.flag_id).limit(2).all()
    flag_a, flag_b = flags[0], flags[1]
    ids = {f.flag_id: f.status for f in flags}   # to put the real data back afterwards
    txn_a = db.session.get(Transaction, flag_a.transaction_id)
    officer_a = db.session.get(Officer, txn_a.officer_id)
    other_officer = Officer.query.filter(Officer.officer_id != officer_a.officer_id).first()

    try:
        anon = app.test_client()
        check("list redirects when not signed in", anon.get("/auditor").status_code == 302)
        check("detail redirects when not signed in", anon.get(f"/auditor/flags/{flag_a.flag_id}").status_code == 302)

        proc = sign_in("t_proc")
        check("process admin cannot open the list", proc.get("/auditor").status_code == 403)
        check("process admin cannot open a flag", proc.get(f"/auditor/flags/{flag_a.flag_id}").status_code == 403)
        t = token(proc, "/process-admin")
        r = proc.post(f"/auditor/flags/{flag_a.flag_id}/decision",
                      data={"decision": "dismiss", "reason": "trying to dismiss as the wrong role", "csrf_token": t})
        check("process admin cannot make a decision", r.status_code == 403)

        aud = sign_in("t_aud")
        r = aud.get("/auditor")
        page = r.get_data(as_text=True)
        check("auditor sees the list", r.status_code == 200 and "Needs a decision" in page and "Review" in page)
        check("the dashboard shows the summary cards and the charts",
              "flags in total" in page and 'id="dash-charts"' in page and "chart.umd.js" in page)
        page = aud.get(f"/auditor?officer={officer_a.officer_id}").get_data(as_text=True)
        check("filtering by officer keeps that officer's flags", txn_a.txn_reference in page)
        page = aud.get(f"/auditor?officer={other_officer.officer_id}&status=Confirmed").get_data(as_text=True)
        check("a filter with no matches says so", "No flagged transactions match" in page)

        r = aud.get(f"/auditor/flags/{flag_a.flag_id}")
        page = r.get_data(as_text=True)
        check("detail page shows the transaction, the scores and the reasons",
              r.status_code == 200 and txn_a.txn_reference in page and "Risk score" in page
              and "What is unusual here" in page)
        check("detail page names the officer", officer_a.name in page)
        check("unknown flag gives 404", aud.get("/auditor/flags/999999").status_code == 404)

        t = token(aud, f"/auditor/flags/{flag_a.flag_id}")
        r = aud.post(f"/auditor/flags/{flag_a.flag_id}/decision", data={"decision": "dismiss", "reason": "a proper reason here"})
        check("a decision without the CSRF token is rejected", r.status_code == 400)
        r = aud.post(f"/auditor/flags/{flag_a.flag_id}/decision",
                     data={"decision": "delete_everything", "reason": "a proper reason here", "csrf_token": t})
        check("an unknown decision value is rejected", r.status_code == 400)

        r = decide(aud, flag_a.flag_id, "dismiss", "too short")
        db.session.expire_all()
        check("a too-short reason is refused and the status is unchanged",
              b"Please write a reason" in r.data and db.session.get(FlaggedTransaction, flag_a.flag_id).status == "Open")

        r = decide(aud, flag_a.flag_id, "under_review", "Asking finance for the invoice before deciding")
        db.session.expire_all()
        check("marking under review works", db.session.get(FlaggedTransaction, flag_a.flag_id).status == "Under review")
        entry = (AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id, AuditLogEntry.action == "flag_under_review")
                 .order_by(AuditLogEntry.log_id.desc()).first())
        aud_user = User.query.filter_by(username="t_aud").first()
        check("the decision is in the audit log with who, what and why",
              entry is not None and entry.user_id == aud_user.user_id and entry.target_id == str(flag_a.flag_id)
              and "invoice" in entry.reason)

        r = decide(aud, flag_a.flag_id, "dismiss", "<script>alert(1)</script> invoice arrived and matches")
        page = r.get_data(as_text=True)
        db.session.expire_all()
        check("dismissing after review works", db.session.get(FlaggedTransaction, flag_a.flag_id).status == "Dismissed")
        check("typed text is shown safely, not run as code",
              "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page)
        check("the decision history lists both decisions", page.count("invoice") >= 2)

        r = decide(aud, flag_a.flag_id, "confirm", "Changing my mind after the fact")
        db.session.expire_all()
        check("a dismissed flag cannot be changed",
              b"already Dismissed" in r.data and db.session.get(FlaggedTransaction, flag_a.flag_id).status == "Dismissed")

        r = decide(aud, flag_b.flag_id, "confirm", "No supporting invoice exists for this payment")
        db.session.expire_all()
        check("confirming works", db.session.get(FlaggedTransaction, flag_b.flag_id).status == "Confirmed")
        page = aud.get("/auditor").get_data(as_text=True)
        txn_b = db.session.get(Transaction, flag_b.transaction_id)
        check("decided flags leave the 'needs a decision' list",
              txn_a.txn_reference not in page and txn_b.txn_reference not in page)
        check("the audit chain is still valid after the decisions", audit.verify_chain()["ok"])
    finally:
        db.session.rollback()
        AuditLogEntry.query.filter(AuditLogEntry.log_id > start_id).delete(synchronize_session=False)
        for fid, original in ids.items():
            FlaggedTransaction.query.filter_by(flag_id=fid).update({"status": original})
        User.query.filter(User.username.like("t\\_%", escape="\\")).delete(synchronize_session=False)
        db.session.commit()
        auth.reset_throttle()

    restored = all(db.session.get(FlaggedTransaction, fid).status == s for fid, s in ids.items())
    check("the real flags are put back as they were", restored and audit.verify_chain()["ok"])

print()
print("All checks passed" if not failures else f"{len(failures)} check(s) failed")