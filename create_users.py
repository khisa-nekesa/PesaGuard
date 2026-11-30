from getpass import getpass

from app import app
from auth import hash_password
from models import db, User

ACCOUNTS = [
    ("superadmin", "superadmin@pesaguard.local", "super_admin"),
    ("processadmin", "processadmin@pesaguard.local", "process_admin"),
    ("auditor1", "auditor1@pesaguard.local", "auditor"),
]

with app.app_context():
    for username, email, role in ACCOUNTS:
        if User.query.filter_by(username=username).first():
            print(f"{username} already exists, skipped")
            continue
        while True:
            password = getpass(f"Choose a password for {username} ({role}): ")
            try:
                password_hash = hash_password(password)
                break
            except ValueError as problem:
                print(problem)
        db.session.add(User(username=username, email=email, password_hash=password_hash, role=role))
        db.session.commit()
        print(f"Created {username}")