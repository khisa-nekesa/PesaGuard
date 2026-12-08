from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    __tablename__ = "users"
    user_id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(
        db.Enum("super_admin", "process_admin", "auditor", name="user_role"),
        nullable=False,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    # True while the account still has a temporary password set by an administrator
    must_change_password = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class Officer(db.Model):
    __tablename__ = "officers"
    officer_id = db.Column(db.Integer, primary_key=True)
    officer_code = db.Column(db.String(10), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    department = db.Column(db.String(100), nullable=False)


class Supplier(db.Model):
    __tablename__ = "suppliers"
    supplier_id = db.Column(db.Integer, primary_key=True)
    supplier_code = db.Column(db.String(10), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)


class ImportLog(db.Model):
    __tablename__ = "import_logs"
    import_id = db.Column(db.Integer, primary_key=True)
    triggered_by = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=True)
    trigger_type = db.Column(
        db.Enum("scheduled", "manual", name="trigger_type"), nullable=False
    )
    started_at = db.Column(db.DateTime, nullable=False)
    rows_loaded = db.Column(db.Integer, nullable=False, default=0)
    rows_rejected = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(
        db.Enum("running", "completed", "failed", name="import_status"),
        nullable=False,
    )


class Transaction(db.Model):
    __tablename__ = "transactions"
    transaction_id = db.Column(db.Integer, primary_key=True)
    txn_reference = db.Column(db.String(20), unique=True, nullable=False)
    officer_id = db.Column(db.Integer, db.ForeignKey("officers.officer_id"), nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.supplier_id"), nullable=False)
    import_id = db.Column(db.Integer, db.ForeignKey("import_logs.import_id"), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    txn_datetime = db.Column(db.DateTime, nullable=False)


class Baseline(db.Model):
    __tablename__ = "baselines"
    baseline_id = db.Column(db.Integer, primary_key=True)
    officer_id = db.Column(db.Integer, db.ForeignKey("officers.officer_id"), nullable=False)
    mean_amount = db.Column(db.Numeric(14, 2), nullable=False)
    std_dev = db.Column(db.Numeric(14, 2), nullable=False)
    txn_count = db.Column(db.Integer, nullable=False)
    computed_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class FlaggedTransaction(db.Model):
    __tablename__ = "flagged_transactions"
    flag_id = db.Column(db.Integer, primary_key=True)
    transaction_id = db.Column(
        db.Integer, db.ForeignKey("transactions.transaction_id"), unique=True, nullable=False
    )
    risk_score = db.Column(db.Numeric(5, 4), nullable=False)
    amount_score = db.Column(db.Numeric(5, 4), nullable=False)
    supplier_score = db.Column(db.Numeric(5, 4), nullable=False)
    timing_score = db.Column(db.Numeric(5, 4), nullable=False)
    status = db.Column(
        db.Enum("Open", "Under review", "Confirmed", "Dismissed", name="flag_status"),
        nullable=False,
        default="Open",
    )
    flagged_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class SystemSetting(db.Model):
    __tablename__ = "system_settings"
    setting_id = db.Column(db.Integer, primary_key=True)
    threshold = db.Column(db.Numeric(3, 2), nullable=False, default=0.9)
    import_schedule = db.Column(db.String(50), nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())


class AuditLogEntry(db.Model):
    __tablename__ = "audit_log_entries"
    log_id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    action = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(50), nullable=False)
    target_id = db.Column(db.String(50), nullable=False)
    reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    prev_hash = db.Column(db.String(64), unique=True, nullable=False)
    entry_hash = db.Column(db.String(64), nullable=False)