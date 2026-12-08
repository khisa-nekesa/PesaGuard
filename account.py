from flask import Blueprint, flash, g, redirect, render_template, request, session

import audit
import auth
from models import db

bp = Blueprint("account", __name__)


@bp.route("/account/password", methods=["GET", "POST"])
@auth.role_required("super_admin", "process_admin", "auditor")
def change_password():
    error = None
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        key = "pw:" + g.user.username   # a separate lockout counter for password changes
        if auth.is_locked(key):
            error = "Too many failed attempts. Try again in 10 minutes."
        elif not auth.check_password(current, g.user.password_hash):
            auth.record_failure(key)
            error = "The current password is not correct."
        elif new != confirm:
            error = "The new passwords do not match."
        elif new == current:
            error = "The new password must be different from the current one."
        else:
            try:
                g.user.password_hash = auth.hash_password(new)
                g.user.must_change_password = False   # the temporary password is gone
            except ValueError as problem:
                error = f"{problem}."
            else:
                auth.clear_failures(key)
                audit.log_action(g.user.user_id, "password_changed", "user", g.user.user_id)
                db.session.commit()
                session["pw"] = auth.password_stamp(g.user.password_hash)  # keep this session, end the others
                flash("Your password was changed. Any other sessions of this account have ended.", "ok")
                return redirect("/")
    return render_template("account_password.html", error=error, min_password=auth.MIN_PASSWORD_LENGTH)