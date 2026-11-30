import os

from apscheduler.schedulers.background import BackgroundScheduler

import importer
from models import SystemSetting

JOB_ID = "auto_import"
_scheduler = BackgroundScheduler()
_app = None


def schedule_time(value):
    """'daily 02:30' gives '02:30'. 'manual' (or anything else) gives None."""
    if value and value.startswith("daily "):
        return value[6:]
    return None


def _run_scheduled_import():
    with _app.app_context():
        importer.run_import("scheduled", None)


def apply_schedule(value):
    """Replace the running job so it matches the saved schedule."""
    if _scheduler.get_job(JOB_ID):
        _scheduler.remove_job(JOB_ID)
    at = schedule_time(value)
    if at:
        hour, minute = at.split(":")
        _scheduler.add_job(_run_scheduled_import, "cron", hour=int(hour), minute=int(minute),
                           id=JOB_ID, replace_existing=True)


def init_scheduler(app):
    """Call once from app.py after the app is created."""
    global _app
    _app = app
    # Flask's debug reloader starts two processes. Only run the scheduler in the real one.
    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return
    _scheduler.start()
    with app.app_context():
        setting = SystemSetting.query.first()
        if setting:
            apply_schedule(setting.import_schedule)