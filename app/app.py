"""Practice Quiz Builder: Flask web app (frontend + application backend)."""
import hashlib
import logging
import os
import re
import secrets
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db
import llm

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("quizbuilder")

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]  # only signs flash messages; auth uses DB sessions

COOKIE = "qb_session"
SESSION_HOURS = 8
MAX_LESSON_CHARS = 8000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- authentication

@app.before_request
def load_user():
    """Every request looks the session token up in the database. If the session was
    logged out, expired, or its user deleted, there is no row and g.user stays None."""
    g.user = None
    token = request.cookies.get(COOKIE)
    if token:
        g.user = db.one(
            """SELECT u.id, u.username, u.role FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = %s AND s.expires_at > now()""", (_hash(token),))


@app.after_request
def no_store(resp):
    """Tell browsers not to keep copies of pages, so Back after logout reloads from the
    server (and lands on sign-in) instead of showing a cached quiz."""
    if not request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.user is None:
            if request.method == "GET":
                return redirect(url_for("login", next=request.path))
            return render_template("error.html", code=401, signin=True,
                                   message="Authentication required. Your session has ended "
                                           "or you are not signed in, so the request was rejected."), 401
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if g.user["role"] != "admin":
            log.warning("forbidden_admin_action user_id=%s path=%s", g.user["id"], request.path)
            return render_template("error.html", code=403,
                                   message="Only the administrator can manage accounts."), 403
        return view(*args, **kwargs)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    user = db.one("SELECT id, password_hash FROM users WHERE username = %s", (username,))
    if not user or not check_password_hash(user["password_hash"], password):
        log.info("login_failed username=%s", username)
        return render_template("login.html", error="Wrong username or password."), 401
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions (token_hash, user_id, expires_at) "
               "VALUES (%s, %s, now() + make_interval(hours => %s))",
               (_hash(token), user["id"], SESSION_HOURS))
    log.info("login_ok user_id=%s", user["id"])
    nxt = request.args.get("next", "")
    resp = redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("home"))
    resp.set_cookie(COOKIE, token, httponly=True, samesite="Lax",
                    secure=os.environ.get("COOKIE_SECURE") == "1", max_age=SESSION_HOURS * 3600)
    return resp


@app.post("/logout")
def logout():
    token = request.cookies.get(COOKIE)
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash = %s", (_hash(token),))
    resp = redirect(url_for("login"))
    resp.delete_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------- quizzes

@app.get("/")
@login_required
def home():
    quizzes = db.all("SELECT id, title, model, elapsed_ms, created_at FROM quizzes "
                     "WHERE owner_id = %s ORDER BY created_at DESC", (g.user["id"],))
    return render_template("home.html", quizzes=quizzes, max_chars=MAX_LESSON_CHARS)


@app.post("/generate")
@login_required
def generate():
    title = request.form.get("title", "").strip()[:200] or "Untitled quiz"
    lesson = request.form.get("lesson", "").strip()
    try:
        n = min(max(int(request.form.get("num_questions", 5)), 1), 8)
    except ValueError:
        n = 5
    if len(lesson) < 50:
        flash("Paste at least a paragraph of lesson text (50+ characters).")
        return redirect(url_for("home"))
    lesson = lesson[:MAX_LESSON_CHARS]
    try:
        result = llm.generate_quiz(lesson, n, g.user["id"])
    except llm.ModelError as exc:
        flash(str(exc))
        return redirect(url_for("home"))
    row = db.execute(
        """INSERT INTO quizzes (owner_id, title, lesson_text, quiz_text, model, elapsed_ms,
                                prompt_tokens, completion_tokens)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (g.user["id"], title, lesson, result["text"], result["model"], result["elapsed_ms"],
         result["prompt_tokens"], result["completion_tokens"]))
    flash(f"Quiz generated in {result['elapsed_ms'] / 1000:.1f} s and saved. Review it below.")
    return redirect(url_for("quiz", quiz_id=row["id"]))


def _owned_quiz(quiz_id):
    """Ownership is checked in the SQL itself: another user's quiz looks exactly like a missing one."""
    quiz = db.one("SELECT * FROM quizzes WHERE id = %s AND owner_id = %s", (quiz_id, g.user["id"]))
    if quiz is None:
        abort(404)
    return quiz


@app.get("/quizzes/<int:quiz_id>")
@login_required
def quiz(quiz_id):
    q = _owned_quiz(quiz_id)
    checks = llm.check_passages(q["quiz_text"], q["lesson_text"])
    return render_template("quiz.html", q=q, checks=checks)


@app.post("/quizzes/<int:quiz_id>")
@login_required
def update_quiz(quiz_id):
    _owned_quiz(quiz_id)
    db.execute("UPDATE quizzes SET quiz_text = %s, updated_at = now() WHERE id = %s AND owner_id = %s",
               (request.form.get("quiz_text", ""), quiz_id, g.user["id"]))
    flash("Your edits were saved.")
    return redirect(url_for("quiz", quiz_id=quiz_id))


@app.post("/quizzes/<int:quiz_id>/delete")
@login_required
def delete_quiz(quiz_id):
    db.execute("DELETE FROM quizzes WHERE id = %s AND owner_id = %s", (quiz_id, g.user["id"]))
    return redirect(url_for("home"))


# ---------------------------------------------------------------- admin: accounts

@app.get("/admin/users")
@admin_required
def admin_users():
    users = db.all("SELECT u.id, u.username, u.role, u.created_at, "
                   "(SELECT count(*) FROM quizzes q WHERE q.owner_id = u.id) AS quizzes "
                   "FROM users u ORDER BY u.role, u.username")
    return render_template("admin.html", users=users)


@app.post("/admin/users")
@admin_required
def admin_create_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not USERNAME_RE.match(username):
        flash("Username must be 3-40 letters, digits, dot, dash or underscore.")
    elif len(password) < 8:
        flash("Password must be at least 8 characters.")
    elif db.one("SELECT 1 FROM users WHERE username = %s", (username,)):
        flash(f"User '{username}' already exists.")
    else:
        db.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'user')",
                   (username, generate_password_hash(password)))
        log.info("user_created by_admin=%s username=%s", g.user["id"], username)
        flash(f"Created regular user '{username}'.")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/<int:user_id>/delete")
@admin_required
def admin_delete_user(user_id):
    # Only regular users can be deleted; the admin cannot delete itself through the app.
    n = db.execute("DELETE FROM users WHERE id = %s AND role = 'user'", (user_id,))
    log.info("user_deleted by_admin=%s user_id=%s deleted=%s", g.user["id"], user_id, n)
    flash("User deleted. Their sessions and saved quizzes were removed." if n else "No such regular user.")
    return redirect(url_for("admin_users"))


# ---------------------------------------------------------------- misc

@app.get("/healthz")
def healthz():
    db.one("SELECT 1")
    return "ok"


@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, message="Not found."), 404
