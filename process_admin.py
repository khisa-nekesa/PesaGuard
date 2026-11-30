from datetime import datetime

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func

import analysis
import audit
import auth
import auto_import
import importer
from models import db, FlaggedTransaction, ImportLog, SystemSetting, Transaction, User

bp = Blueprint("process_admin", __name__)

MIN_REASON = 10
MAX_REASON = 200   # leaves room in the audit log's 255 characters for the old and new values


def get_settings():
    """The one settings row. It is created with the defaults the first time it is needed."""
    setting = SystemSetting.query.first()
    if setting is None:
        setting = SystemSetting(threshold=analysis.DEFAULT_THRESHOLD, import_schedule="manual")
        db.session.add(setting)
        db.session.commit()
    return setting


@bp.route("/process-admin")
@auth.role_required("process_admin")
def dashboard():
    setting = get_settings()
    imports = (
        db.session.query(ImportLog, User.username)
        .outerjoin(User, ImportLog.triggered_by == User.user_id)
        .order_by(ImportLog.import_id.desc())
        .limit(20)
        .all()
    )
    new_flags = dict(
        db.session.query(Transaction.import_id, func.count(FlaggedTransaction.flag_id))
        .join(FlaggedTransaction, FlaggedTransaction.transaction_id == Transaction.transaction_id)
        .group_by(Transaction.import_id)
        .all()
    )
    at = auto_import.schedule_time(setting.import_schedule)
    return render_template(
        "process_admin.html",
        threshold=analysis.current_threshold(),
        min_threshold=analysis.MIN_THRESHOLD,
        max_threshold=analysis.MAX_THRESHOLD,
        setting=setting,
        schedule_mode="daily" if at else "manual",
        schedule_time=at or "02:00",
        changed_by=db.session.get(User, setting.updated_by) if setting.updated_by else None,
        waiting=len(importer.pending_files()),
        imports=imports,
        new_flags=new_flags,
        min_reason=MIN_REASON,
        max_reason=MAX_REASON,
    )


@bp.route("/process-admin/settings", methods=["POST"])
@auth.role_required("process_admin")
def save_settings():
    back = redirect(url_for("process_admin.dashboard"))
    setting = get_settings()

    # Threshold
    try:
        new_value = round(analysis.validate_threshold(request.form.get("threshold", "").strip()), 2)
    except ValueError as problem:
        flash(f"{problem}.", "error")
        return back
    old_value = round(analysis.current_threshold(), 2)
    threshold_changed = new_value != old_value
    reason = request.form.get("reason", "").strip()
    if threshold_changed and not (MIN_REASON <= len(reason) <= MAX_REASON):
        flash(f"Please write a reason of {MIN_REASON} to {MAX_REASON} characters for the threshold change.", "error")
        return back

    # Schedule
    if request.form.get("schedule_mode") == "daily":
        at = request.form.get("schedule_time", "").strip()
        try:
            datetime.strptime(at, "%H:%M")
        except ValueError:
            flash("Please choose a valid time for the daily import.", "error")
            return back
        new_schedule = f"daily {at}"
    else:
        new_schedule = "manual"
    old_schedule = setting.import_schedule or "manual"
    schedule_changed = new_schedule != old_schedule

    if not threshold_changed and not schedule_changed:
        flash("Nothing to save: the settings are unchanged.", "error")
        return back

    if threshold_changed:
        setting.threshold = new_value
        audit.log_action(g.user.user_id, "threshold_changed", "setting", setting.setting_id,
                         f"{old_value:.2f} to {new_value:.2f}: {reason}")
    if schedule_changed:
        setting.import_schedule = new_schedule
        audit.log_action(g.user.user_id, "schedule_changed", "setting", setting.setting_id,
                         f"{old_schedule} to {new_schedule}")
    setting.updated_by = g.user.user_id
    setting.updated_at = datetime.now()
    db.session.commit()  # the new values and their audit entries are saved together

    if schedule_changed:
        auto_import.apply_schedule(new_schedule)
    flash("Settings saved. The threshold applies to the next import.", "ok")
    return back


@bp.route("/process-admin/import", methods=["POST"])
@auth.role_required("process_admin")
def run_import_now():
    result = importer.run_import("manual", g.user.user_id)
    if result["ok"] and result["import_id"] is not None:
        audit.log_action(g.user.user_id, "import_run", "import", result["import_id"],
                         f"{result['loaded']} loaded, {result['rejected']} rejected, {result['flagged']} new flags")
        db.session.commit()
    flash(result["message"], "ok" if result["ok"] else "error")
    return redirect(url_for("process_admin.dashboard"))


@bp.route("/process-admin/upload", methods=["POST"])
@auth.role_required("process_admin")
def manual_upload():
    back = redirect(url_for("process_admin.dashboard"))
    file = request.files.get("batch_file")
    if file is None or not file.filename:
        flash("Please choose a CSV file to upload.", "error")
        return back
    if not file.filename.lower().endswith(".csv"):
        flash("Only .csv files can be uploaded.", "error")
        return back

    importer.INCOMING_DIR.mkdir(exist_ok=True)
    # The saved name is made by the server, never taken from the upload
    path = importer.INCOMING_DIR / f"upload_{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    file.save(path)
    if path.stat().st_size > importer.MAX_FILE_BYTES:
        path.unlink()
        flash("That file is larger than 5 MB.", "error")
        return back

    result = importer.run_import("manual", g.user.user_id)
    if result["ok"] and result["import_id"] is not None:
        audit.log_action(g.user.user_id, "import_run", "import", result["import_id"],
                         f"manual upload: {result['loaded']} loaded, {result['rejected']} rejected, "
                         f"{result['flagged']} new flags")
        db.session.commit()
    flash(result["message"], "ok" if result["ok"] else "error")
    return back