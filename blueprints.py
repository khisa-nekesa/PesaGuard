from account import bp as account_bp
from auditor import bp as auditor_bp
from process_admin import bp as process_admin_bp
from super_admin import bp as super_admin_bp


def register_blueprints(app):
    for blueprint in (account_bp, auditor_bp, process_admin_bp, super_admin_bp):
        app.register_blueprint(blueprint)