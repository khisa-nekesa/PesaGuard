import os
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

import audit
import auth
from blueprints import register_blueprints
from models import db, User

load_dotenv()

app = Flask(__name__)
if os.environ.get("BEHIND_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=15)  # idle timeout
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "0") == "1"  # set to 1 on HTTPS

db.init_app(app)
register_blueprints(app)

import auto_import
auto_import.init_scheduler(app)

HOME_PAGE = {
    "super_admin": "/super-admin",
    "process_admin": "/process-admin",
    "auditor": "/auditor",
}


@app.before_request
def load_user_and_check_csrf():
    # Who is this? Look them up in the database on every request.
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        user = db.session.get(User, user_id)
        if (user is None or not user.is_active
                or session.get("pw") != auth.password_stamp(user.password_hash)):
            session.clear()  # unknown, deactivated, or the password changed since this session began
        else:
            g.user = user
    # Every form submission must carry the token that was issued with the page
    if request.method == "POST" and not auth.csrf_is_valid(request.form.get("csrf_token", "")):
        abort(400)
    # A temporary password must be replaced before anything else can be used
    if (g.user is not None and g.user.must_change_password
            and request.endpoint not in ("account.change_password", "logout", "static")):
        flash("You are using a temporary password. Choose your own password to continue.", "error")
        return redirect(url_for("account.change_password"))


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if g.get("user") is not None:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def template_values():
    return {"csrf_token": auth.csrf_token, "user": g.get("user")}


@app.route("/")
def index():
    if g.user is None:
        return redirect(url_for("login"))
    return redirect(HOME_PAGE[g.user.role])


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        if auth.is_locked(username):
            error = "Too many failed attempts. Try again in 10 minutes."
        else:
            found = User.query.filter_by(username=username).first()
            password_ok = auth.check_password(password, found.password_hash if found else None)
            if password_ok and found.is_active:
                auth.clear_failures(username)
                audit.log_action(found.user_id, "login", "user", found.user_id)
                db.session.commit()
                session.clear()  # start a fresh session on every login
                session.permanent = True
                session["user_id"] = found.user_id
                session["pw"] = auth.password_stamp(found.password_hash)
                return redirect(url_for("index"))
            auth.record_failure(username)
            if found is not None:  # only known accounts can be named in the audit log
                audit.log_action(found.user_id, "login_failed", "user", found.user_id,
                                 reason="account inactive" if password_ok else "wrong password")
                db.session.commit()
            error = "Invalid username or password."  # same message for every kind of failure
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    if g.user is not None:
        audit.log_action(g.user.user_id, "logout", "user", g.user.user_id)
        db.session.commit()
    session.clear()
    return redirect(url_for("login"))


@app.errorhandler(403)
def forbidden(error):
    return render_template("page.html", title="Access denied",
                           note="Your role is not allowed to open this page."), 403