"""Command-line setup tool. Run inside the web container on the EC2 host:

    docker compose exec web python manage.py init-db
    docker compose exec web python manage.py create-admin
"""
import getpass
import re
import sys

from werkzeug.security import generate_password_hash

import db

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")


def init_db():
    db.init_schema()
    print("Database schema is ready (tables: users, sessions, quizzes).")


def create_admin():
    existing = db.one("SELECT username FROM users WHERE role = 'admin'")
    if existing:
        print(f"An admin account already exists ('{existing['username']}'). Nothing was changed.")
        sys.exit(1)
    username = input("Admin username: ").strip()
    if not USERNAME_RE.match(username):
        sys.exit("Username must be 3-40 letters, digits, dot, dash or underscore.")
    password = getpass.getpass("Admin password (min 8 chars): ")
    if len(password) < 8:
        sys.exit("Password too short.")
    if getpass.getpass("Repeat password: ") != password:
        sys.exit("Passwords do not match.")
    db.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'admin')",
               (username, generate_password_hash(password)))
    print(f"Admin account '{username}' created (password stored as a salted hash).")


COMMANDS = {"init-db": init_db, "create-admin": create_admin}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(f"usage: python manage.py [{' | '.join(COMMANDS)}]")
    COMMANDS[sys.argv[1]]()
