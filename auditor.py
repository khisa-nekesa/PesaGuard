import csv
from datetime import datetime
from io import BytesIO, StringIO
from math import ceil

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select

import analysis
import audit
import auth
from models import (db, AuditLogEntry, FlaggedTransaction, Officer, Supplier, Transaction, User)

bp = Blueprint("auditor", __name__)

STATUSES = ("Open", "Under review", "Confirmed", "Dismissed")
PER_PAGE = 20
MIN_REASON = 10     # a decision needs a real reason, not "ok"
MAX_REASON = 255    # the size of the audit log's reason column

# decision button -> (new status, audit log action)
DECISIONS = {
    "under_review": ("Under review", "flag_under_review"),
    "confirm": ("Confirmed", "flag_confirmed"),
    "dismiss": ("Dismissed", "flag_dismissed"),
}
# Confirmed and Dismissed are final
ALLOWED_NEXT = {
    "Open": {"Under review", "Confirmed", "Dismissed"},
    "Under review": {"Confirmed", "Dismissed"},
}
RISK_BANDS = ("Below 0.90", "0.90 to 0.99", "1.00")


def _summary():
    """The numbers and chart data for the top of the dashboard.
    They cover all flags, whatever the list filter below is set to."""
    rows = (
        db.session.query(FlaggedTransaction.status, FlaggedTransaction.risk_score, Transaction.amount, Officer.name)
        .join(Transaction, FlaggedTransaction.transaction_id == Transaction.transaction_id)
        .join(Officer, Transaction.officer_id == Officer.officer_id)
        .all()
    )
    by_status = {s: 0 for s in STATUSES}
    by_officer = {}
    by_band = {band: 0 for band in RISK_BANDS}
    value_at_risk = 0.0
    for status, score, amount, officer_name in rows:
        by_status[status] = by_status.get(status, 0) + 1
        if status in ("Open", "Under review"):
            value_at_risk += float(amount)
            by_officer[officer_name] = by_officer.get(officer_name, 0) + 1
        score = float(score)
        if score >= 1:
            by_band["1.00"] += 1
        elif score >= 0.90:
            by_band["0.90 to 0.99"] += 1
        else:
            by_band["Below 0.90"] += 1

    total_transactions = db.session.query(func.count(Transaction.transaction_id)).scalar() or 0
    flag_rate = (len(rows) / total_transactions * 100) if total_transactions else 0.0
    officers_sorted = sorted(by_officer.items(), key=lambda item: item[1], reverse=True)

    kpis = {
        "total_flags": len(rows),
        "value_at_risk": value_at_risk,
        "total_transactions": total_transactions,
        "flag_rate": flag_rate,
    }
    charts = {
        "status": {"labels": list(STATUSES), "values": [by_status[s] for s in STATUSES]},
        "officer": {"labels": [name for name, _ in officers_sorted], "values": [n for _, n in officers_sorted]},
        "risk": {"labels": list(RISK_BANDS), "values": [by_band[b] for b in RISK_BANDS]},
    }
    return kpis, charts


def _flag_query(status, officer_id):
    """The list of flags for a status and officer filter. The list page and the exports both use it,
    so a download always matches what the auditor is looking at."""
    query = (
        select(FlaggedTransaction, Transaction, Officer, Supplier)
        .join(Transaction, FlaggedTransaction.transaction_id == Transaction.transaction_id)
        .join(Officer, Transaction.officer_id == Officer.officer_id)
        .join(Supplier, Transaction.supplier_id == Supplier.supplier_id)
    )
    if status in STATUSES:
        query = query.where(FlaggedTransaction.status == status)
    else:
        status = "attention"  # Open and Under review: the ones that still need a decision
        query = query.where(FlaggedTransaction.status.in_(("Open", "Under review")))
    if officer_id:
        query = query.where(Transaction.officer_id == officer_id)
    query = query.order_by(FlaggedTransaction.risk_score.desc(), Transaction.txn_datetime.desc())
    return query, status


@bp.route("/auditor")
@auth.role_required("auditor")
def dashboard():
    status = request.args.get("status", "attention")
    officer_id = request.args.get("officer", type=int)
    page = request.args.get("page", 1, type=int)
    query, status = _flag_query(status, officer_id)

    total = db.session.execute(select(func.count()).select_from(query.order_by(None).subquery())).scalar()
    pages = max(1, ceil(total / PER_PAGE))
    page = min(max(page, 1), pages)
    rows = db.session.execute(query.limit(PER_PAGE).offset((page - 1) * PER_PAGE)).all()
    counts = dict(db.session.query(FlaggedTransaction.status, db.func.count()).group_by(FlaggedTransaction.status).all())
    kpis, charts = _summary()
    return render_template(
        "auditor_list.html",
        rows=rows,
        page=page,
        pages=pages,
        total=total,
        status=status,
        officer_id=officer_id,
        officers=Officer.query.order_by(Officer.name).all(),
        counts={s: counts.get(s, 0) for s in STATUSES},
        statuses=STATUSES,
        kpis=kpis,
        charts=charts,
    )


EXPORT_HEADER = ["Transaction", "Officer", "Department", "Supplier", "Amount (KES)", "Date and time", "Risk score", "Status"]


def _safe(value):
    """A spreadsheet treats text that starts with = + - or @ as a formula. Put a quote in front, so
    a name or reference taken from the data can never run as one."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _export_rows(fmt):
    """The flags that match the current filter, as plain rows. The download is written to the audit log."""
    status = request.args.get("status", "attention")
    officer_id = request.args.get("officer", type=int)
    query, status = _flag_query(status, officer_id)
    data = []
    for flag, txn, officer, supplier in db.session.execute(query).all():
        data.append([_safe(txn.txn_reference), _safe(officer.name), _safe(officer.department), _safe(supplier.name),
                     float(txn.amount), txn.txn_datetime.strftime("%Y-%m-%d %H:%M"), float(flag.risk_score), flag.status])
    audit.log_action(g.user.user_id, "report_exported", "report", 0,
                     f"{fmt} export of {len(data)} flag(s), filter: {status}")
    db.session.commit()
    return data


def _download(body, mimetype, extension):
    name = f"pesaguard_flags_{datetime.now():%Y%m%d_%H%M}.{extension}"
    return Response(body, mimetype=mimetype, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
    })


@bp.route("/auditor/export.csv")
@auth.role_required("auditor")
def export_csv():
    data = _export_rows("CSV")
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_HEADER)
    for row in data:
        writer.writerow(row[:4] + [f"{row[4]:.2f}"] + row[5:6] + [f"{row[6]:.2f}"] + row[7:])
    # the leading mark lets Excel read the file as UTF-8
    return _download("\ufeff" + out.getvalue(), "text/csv", "csv")


@bp.route("/auditor/export.xlsx")
@auth.role_required("auditor")
def export_xlsx():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        flash("Excel export is not installed on this server. Use the CSV download instead.", "error")
        return redirect(url_for("auditor.dashboard"))
    data = _export_rows("Excel")
    book = Workbook()
    sheet = book.active
    sheet.title = "Flagged transactions"
    sheet.append(EXPORT_HEADER)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in data:
        sheet.append(row)
    for cell in sheet["E"][1:]:
        cell.number_format = "#,##0.00"
    for cell in sheet["G"][1:]:
        cell.number_format = "0.00"
    for column in sheet.columns:
        width = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
        sheet.column_dimensions[column[0].column_letter].width = min(width + 2, 40)
    sheet.freeze_panes = "A2"
    out = BytesIO()
    book.save(out)
    return _download(out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx")


@bp.route("/auditor/flags/<int:flag_id>")
@auth.role_required("auditor")
def flag_detail(flag_id):
    flag = db.session.get(FlaggedTransaction, flag_id)
    if flag is None:
        abort(404)
    txn = db.session.get(Transaction, flag.transaction_id)
    history = (
        db.session.query(AuditLogEntry, User.username)
        .join(User, AuditLogEntry.user_id == User.user_id)
        .filter(AuditLogEntry.target_type == "flag", AuditLogEntry.target_id == str(flag.flag_id))
        .order_by(AuditLogEntry.log_id)
        .all()
    )
    return render_template(
        "auditor_detail.html",
        flag=flag,
        txn=txn,
        officer=db.session.get(Officer, txn.officer_id),
        supplier=db.session.get(Supplier, txn.supplier_id),
        context=analysis.officer_context(txn),
        history=history,
        can_decide=flag.status in ALLOWED_NEXT,
        next_options=ALLOWED_NEXT.get(flag.status, set()),
        min_reason=MIN_REASON,
        max_reason=MAX_REASON,
    )


@bp.route("/auditor/flags/<int:flag_id>/decision", methods=["POST"])
@auth.role_required("auditor")
def decide(flag_id):
    choice = request.form.get("decision", "")
    reason = request.form.get("reason", "").strip()
    if choice not in DECISIONS:
        abort(400)
    new_status, action = DECISIONS[choice]
    back = redirect(url_for("auditor.flag_detail", flag_id=flag_id))

    if not (MIN_REASON <= len(reason) <= MAX_REASON):
        flash(f"Please write a reason of {MIN_REASON} to {MAX_REASON} characters.", "error")
        return back

    # Lock the row, so two auditors cannot decide the same flag at the same moment
    flag = db.session.query(FlaggedTransaction).filter_by(flag_id=flag_id).with_for_update().first()
    if flag is None:
        abort(404)
    if new_status not in ALLOWED_NEXT.get(flag.status, set()):
        flash(f"This flag is already {flag.status}, so that decision is not allowed.", "error")
        return back

    flag.status = new_status
    audit.log_action(g.user.user_id, action, "flag", flag.flag_id, reason)
    db.session.commit()  # the new status and its audit entry are saved together
    flash(f"Flag marked {new_status}.", "ok")
    return back