import re
from math import ceil

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import audit
import auth
from models import db, AuditLogEntry, User

bp = Blueprint("super_admin", __name__)

ROLES = ("super_admin", "process_admin", "auditor")
USERNAME_PATTERN = re.compile(r"^[a-z0-9._-]{3,30}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_REASON = 10
MAX_REASON = 200
PER_PAGE = 30


def _username_problem(name):
    if not USERNAME_PATTERN.match(name):
        return "A username must be 3 to 30 characters: lowercase letters, digits, dot, dash or underscore."
    return None


def _target_user(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    return user


def _detail(user_id):
    return redirect(url_for("super_admin.user_detail", user_id=user_id))


def _reason_problem(reason):
    if not (MIN_REASON <= len(reason) <= MAX_REASON):
        return f"Please write a reason of {MIN_REASON} to {MAX_REASON} characters."
    return None


# ---------------------------------------------------------------- accounts

@bp.route("/super-admin")
@auth.role_required("super_admin")
def dashboard():
    users = User.query.order_by(User.role, User.username).all()
    last_login = dict(
        db.session.query(AuditLogEntry.user_id, func.max(AuditLogEntry.created_at))
        .filter(AuditLogEntry.action == "login")
        .group_by(AuditLogEntry.user_id)
        .all()
    )
    return render_template("super_users.html", users=users, last_login=last_login,
                           roles=ROLES, min_password=auth.MIN_PASSWORD_LENGTH)


@bp.route("/super-admin/users", methods=["POST"])
@auth.role_required("super_admin")
def create_user():
    back = redirect(url_for("super_admin.dashboard"))
    username = request.form.get("username", "").strip().lower()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "")
    password = request.form.get("password", "")

    problem = _username_problem(username)
    if problem is None and (not EMAIL_PATTERN.match(email) or len(email) > 120):
        problem = "Please enter a valid email address."
    if problem is None and role not in ROLES:
        problem = "Please choose a role."
    if problem is None:
        try:
            password_hash = auth.hash_password(password)
        except ValueError as error:
            problem = f"{error}."
    if problem is None and User.query.filter_by(username=username).first():
        problem = "That username is already taken."
    if problem is None and User.query.filter_by(email=email).first():
        problem = "That email address is already in use."
    if problem:
        flash(problem, "error")
        return back

    user = User(username=username, email=email, password_hash=password_hash, role=role,
                must_change_password=True)
    db.session.add(user)
    db.session.flush()   # gives the new account its number, so the audit entry can name it
    audit.log_action(g.user.user_id, "user_created", "user", user.user_id, f"role: {role}")
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("That username or email address is already in use.", "error")
        return back
    flash(f"Account {username} created with a temporary password. They must choose their own at first sign-in.", "ok")
    return back


@bp.route("/super-admin/users/<int:user_id>")
@auth.role_required("super_admin")
def user_detail(user_id):
    target = _target_user(user_id)
    recent = (AuditLogEntry.query.filter_by(user_id=user_id)
              .order_by(AuditLogEntry.log_id.desc()).limit(10).all())
    return render_template("super_user_detail.html", target=target, recent=recent,
                           is_self=(target.user_id == g.user.user_id),
                           min_reason=MIN_REASON, max_reason=MAX_REASON,
                           min_password=auth.MIN_PASSWORD_LENGTH)


@bp.route("/super-admin/users/<int:user_id>/rename", methods=["POST"])
@auth.role_required("super_admin")
def rename_user(user_id):
    target = _target_user(user_id)
    new_name = request.form.get("username", "").strip().lower()
    problem = _username_problem(new_name)
    if problem is None and new_name == target.username:
        problem = "That is already the username."
    if problem is None and User.query.filter(User.username == new_name, User.user_id != user_id).first():
        problem = "That username is already taken."
    if problem:
        flash(problem, "error")
        return _detail(user_id)

    old_name = target.username
    target.username = new_name
    audit.log_action(g.user.user_id, "user_renamed", "user", target.user_id, f"{old_name} to {new_name}")
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("That username is already taken.", "error")
        return _detail(user_id)
    flash(f"Renamed {old_name} to {new_name}.", "ok")
    return _detail(user_id)


@bp.route("/super-admin/users/<int:user_id>/status", methods=["POST"])
@auth.role_required("super_admin")
def change_status(user_id):
    action = request.form.get("action", "")
    if action not in ("deactivate", "reactivate"):
        abort(400)
    reason = request.form.get("reason", "").strip()
    problem = _reason_problem(reason)
    if problem:
        flash(problem, "error")
        return _detail(user_id)

    target = db.session.query(User).filter_by(user_id=user_id).with_for_update().first()
    if target is None:
        abort(404)

    if action == "deactivate":
        if target.user_id == g.user.user_id:
            problem = "You cannot deactivate your own account."
        elif not target.is_active:
            problem = "This account is already inactive."
        elif target.role == "super_admin" and User.query.filter(
                User.role == "super_admin", User.is_active.is_(True), User.user_id != target.user_id).count() == 0:
            problem = "There must always be at least one active Super Admin."
        if problem:
            flash(problem, "error")
            return _detail(user_id)
        target.is_active = False
        audit.log_action(g.user.user_id, "user_deactivated", "user", target.user_id, reason)
        message = f"{target.username} was deactivated. Any open session ended at once."
    else:
        if target.is_active:
            flash("This account is already active.", "error")
            return _detail(user_id)
        target.is_active = True
        audit.log_action(g.user.user_id, "user_reactivated", "user", target.user_id, reason)
        message = f"{target.username} was reactivated."
    db.session.commit()
    flash(message, "ok")
    return _detail(user_id)


@bp.route("/super-admin/users/<int:user_id>/password", methods=["POST"])
@auth.role_required("super_admin")
def reset_password(user_id):
    target = _target_user(user_id)
    if target.user_id == g.user.user_id:
        flash("To change your own password, use 'Change password' at the top of the page.", "error")
        return _detail(user_id)
    reason = request.form.get("reason", "").strip()
    problem = _reason_problem(reason)
    if problem is None:
        try:
            new_hash = auth.hash_password(request.form.get("new_password", ""))
        except ValueError as error:
            problem = f"{error}."
    if problem:
        flash(problem, "error")
        return _detail(user_id)

    target.password_hash = new_hash
    target.must_change_password = True   # the temporary password must be replaced at next sign-in
    audit.log_action(g.user.user_id, "password_reset", "user", target.user_id, reason)
    db.session.commit()
    auth.clear_failures(target.username)
    flash(f"Password reset for {target.username}. Their open sessions ended. They must choose their own password at next sign-in.", "ok")
    return _detail(user_id)


# --------------------------------------------------------------- audit log

@bp.route("/super-admin/audit")
@auth.role_required("super_admin")
def audit_log():
    action = request.args.get("action", "")
    user_id = request.args.get("user", type=int)
    page = request.args.get("page", 1, type=int)

    query = select(AuditLogEntry, User.username).join(User, AuditLogEntry.user_id == User.user_id)
    if action:
        query = query.where(AuditLogEntry.action == action)
    if user_id:
        query = query.where(AuditLogEntry.user_id == user_id)
    query = query.order_by(AuditLogEntry.log_id.desc())

    total = db.session.execute(select(func.count()).select_from(query.order_by(None).subquery())).scalar()
    pages = max(1, ceil(total / PER_PAGE))
    page = min(max(page, 1), pages)
    rows = db.session.execute(query.limit(PER_PAGE).offset((page - 1) * PER_PAGE)).all()

    return render_template(
        "super_audit.html",
        rows=rows, page=page, pages=pages, total=total,
        action=action, user_id=user_id,
        actions=[a[0] for a in db.session.query(AuditLogEntry.action).distinct().order_by(AuditLogEntry.action)],
        users=User.query.order_by(User.username).all(),
        head=AuditLogEntry.query.order_by(AuditLogEntry.log_id.desc()).first(),
    )


@bp.route("/super-admin/audit/verify", methods=["POST"])
@auth.role_required("super_admin")
def verify_audit():
    result = audit.verify_chain()
    if result["ok"]:
        flash(f"Chain verified: {result['checked']} entries, no tampering found. "
              f"Latest fingerprint: {result['head_hash'][:16]}", "ok")
    else:
        flash(f"Chain BROKEN at entry #{result['bad_log_id']}: {result['problem']}.", "error")

    written_down = request.form.get("anchor", "").strip()
    if written_down:
        found = audit.find_fingerprint(written_down)
        if found is None:
            flash("The fingerprint you entered is not in the log. It was mistyped, or entries were removed.", "error")
        else:
            flash(f"The fingerprint you entered matches entry #{found[0]}. {found[1]} entries have been added since.", "ok")
    return redirect(url_for("super_admin.audit_log"))