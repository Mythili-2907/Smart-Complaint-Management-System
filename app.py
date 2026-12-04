"""Smart Complaint Management System - Flask + SQLite coursework project.

Demo app for local development. Configure a strong SECRET_KEY and admin password
before deployment. This project is not an official Andhra Pradesh government portal.
"""
from __future__ import annotations

import csv
import io
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, flash, make_response, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("SCM_DATABASE", INSTANCE_DIR / "complaints.db"))

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-this-secret-key"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

CATEGORIES = [
    "Road Issue", "Water Supply", "Drainage / Sanitation", "Street Light",
    "Electricity", "Garbage Collection", "Public Health", "Other",
]
STATUSES = ["Submitted", "In Progress", "Resolved", "Rejected"]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def init_db() -> None:
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            mobile TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS complaint_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE
        )""")
        # Keep and upgrade the database supplied in the original ZIP.
        conn.execute("""CREATE TABLE IF NOT EXISTS complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            mobile TEXT NOT NULL DEFAULT '',
            complaint TEXT NOT NULL DEFAULT 'Other',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Submitted',
            tracking_id TEXT NOT NULL UNIQUE,
            user_id INTEGER,
            location TEXT NOT NULL DEFAULT '',
            latitude REAL,
            longitude REAL,
            priority TEXT NOT NULL DEFAULT 'Normal',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            assigned_to TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
        )""")
        cols = table_columns(conn, "complaints")
        additions = {
            "user_id": "INTEGER",
            "location": "TEXT NOT NULL DEFAULT ''",
            "latitude": "REAL",
            "longitude": "REAL",
            "priority": "TEXT NOT NULL DEFAULT 'Normal'",
            "created_at": "TEXT NOT NULL DEFAULT ''",
            "updated_at": "TEXT NOT NULL DEFAULT ''",
            "assigned_to": "TEXT NOT NULL DEFAULT ''",
        }
        for col, definition in additions.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE complaints ADD COLUMN {col} {definition}")
        # Ensure the legacy table has a tracking_id column, and backfill metadata.
        cols = table_columns(conn, "complaints")
        if "tracking_id" not in cols:
            conn.execute("ALTER TABLE complaints ADD COLUMN tracking_id TEXT")
        legacy = conn.execute("SELECT id, status, tracking_id, created_at, updated_at, priority FROM complaints").fetchall()
        for row in legacy:
            tracking = row["tracking_id"] or f"SCM-{row['id']:06d}"
            status = row["status"] or "Submitted"
            if status == "Pending":
                status = "Submitted"
            created = row["created_at"] or now_iso()
            updated = row["updated_at"] or created
            priority = row["priority"] or classify_priority(status, "")
            conn.execute("UPDATE complaints SET tracking_id=?, status=?, created_at=?, updated_at=?, priority=? WHERE id=?",
                         (tracking, status, created, updated, priority, row["id"]))
            existing = conn.execute("SELECT COUNT(*) FROM complaint_history WHERE complaint_id=?", (row["id"],)).fetchone()[0]
            if not existing:
                conn.execute("INSERT INTO complaint_history (complaint_id,status,note,created_at) VALUES (?,?,?,?)",
                             (row["id"], status, "Imported from the original project database." if row["created_at"] else "Complaint record created.", created))
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_complaints_tracking_id ON complaints(tracking_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_complaints_status ON complaints(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_complaints_created_at ON complaints(created_at)")
        # Create a demo admin account only if none exists. Change via environment variables for real use.
        admin_username = os.environ.get("ADMIN_USERNAME", "admin")
        admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")
        exists = conn.execute("SELECT id FROM users WHERE username=?", (admin_username,)).fetchone()
        if not exists:
            conn.execute("INSERT INTO users(full_name,username,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                         ("System Administrator", admin_username, generate_password_hash(admin_password), "admin", now_iso()))
        conn.commit()


def classify_category(text: str) -> str:
    """Lightweight offline category suggestion; this is a transparent rule-based demo, not an ML model."""
    t = (text or "").lower()
    rules = [
        ("Water Supply", ["water", "tap", "pipeline", "drinking", "leakage"]),
        ("Road Issue", ["road", "pothole", "street damaged", "footpath"]),
        ("Drainage / Sanitation", ["drain", "sewage", "sanitation", "overflow", "stagnant"]),
        ("Street Light", ["street light", "streetlight", "lamp post", "dark road"]),
        ("Electricity", ["electricity", "power cut", "transformer", "electric pole"]),
        ("Garbage Collection", ["garbage", "waste", "dustbin", "rubbish", "trash"]),
        ("Public Health", ["health", "mosquito", "fever camp", "public clinic"]),
    ]
    for category, keywords in rules:
        if any(word in t for word in keywords):
            return category
    return "Other"


def classify_priority(category: str, description: str) -> str:
    text = f"{category} {description}".lower()
    if any(word in text for word in ["emergency", "danger", "exposed wire", "overflow", "severe", "urgent"]):
        return "High"
    if category in ("Water Supply", "Electricity", "Drainage / Sanitation", "Public Health"):
        return "High"
    if category in ("Road Issue", "Street Light"):
        return "Medium"
    return "Normal"


def login_required(role: str | None = None):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login", next=request.path))
            if role and session.get("role") != role:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def generate_tracking_id(conn: sqlite3.Connection) -> str:
    while True:
        candidate = "APSC-" + secrets.token_hex(3).upper()
        if not conn.execute("SELECT 1 FROM complaints WHERE tracking_id=?", (candidate,)).fetchone():
            return candidate


def get_complaint_or_404(complaint_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM complaints WHERE id=?", (complaint_id,)).fetchone()
    if not row:
        abort(404)
    return row


@app.context_processor
def inject_globals():
    return {"current_year": datetime.now().year, "categories": CATEGORIES, "statuses": STATUSES}


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(self)")
    return response


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip().lower()
        mobile = request.form.get("mobile", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if len(name) < 2 or len(name) > 100:
            flash("Enter your full name (2–100 characters).", "error")
        elif not re.fullmatch(r"[a-z0-9_.-]{3,30}", username):
            flash("Username must be 3–30 characters and use letters, numbers, dot, underscore or hyphen.", "error")
        elif mobile and not re.fullmatch(r"[0-9+() -]{7,18}", mobile):
            flash("Enter a valid contact number.", "error")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        else:
            try:
                with get_db() as conn:
                    conn.execute("INSERT INTO users(full_name,username,password_hash,role,mobile,created_at) VALUES(?,?,?,?,?,?)",
                                 (name, username, generate_password_hash(password), "user", mobile, now_iso()))
                    conn.commit()
                flash("Account created. You can now log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That username is already taken.", "error")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as conn:
            user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            flash(f"Welcome, {user['full_name']}.", "success")
            next_url = request.args.get("next", "")
            if next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return redirect(url_for("admin_dashboard" if user["role"] == "admin" else "user_dashboard"))
        flash("Invalid username or password.", "error")
    return render_template("login.html", admin_mode=False)


@app.route("/admin-login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as conn:
            user = conn.execute("SELECT * FROM users WHERE username=? AND role='admin'", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = "admin"
            flash("Administrator login successful.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Invalid administrator credentials.", "error")
    return render_template("login.html", admin_mode=True)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("home"))


@app.route("/api/classify", methods=["POST"])
def classify_complaint_api():
    payload = request.get_json(silent=True) or {}
    text = str(payload.get("description", ""))[:2000]
    if len(text.strip()) < 5:
        return {"error": "Enter a little more detail before requesting a suggestion."}, 400
    category = classify_category(text)
    return {"category": category, "priority": classify_priority(category, text),
            "note": "Offline keyword-based suggestion for this project demo; please verify the category."}


@app.route("/complaints/new", methods=["GET", "POST"])
@login_required("user")
def new_complaint():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        mobile = request.form.get("mobile", "").strip()
        category = request.form.get("complaint", "").strip()
        description = request.form.get("description", "").strip()
        location = request.form.get("location", "").strip()
        lat = request.form.get("latitude", "").strip()
        lon = request.form.get("longitude", "").strip()
        if len(name) < 2 or len(name) > 100:
            flash("Please enter your full name.", "error")
        elif not re.fullmatch(r"[0-9+() -]{10,18}", mobile):
            flash("Please enter a valid mobile number.", "error")
        elif category not in CATEGORIES:
            flash("Please select a valid complaint category.", "error")
        elif len(description) < 10 or len(description) > 2000:
            flash("Description should be between 10 and 2,000 characters.", "error")
        elif len(location) < 3 or len(location) > 200:
            flash("Please enter the complaint location or area.", "error")
        else:
            try:
                latitude = float(lat) if lat else None
                longitude = float(lon) if lon else None
                if latitude is not None and not -90 <= latitude <= 90:
                    raise ValueError
                if longitude is not None and not -180 <= longitude <= 180:
                    raise ValueError
            except ValueError:
                flash("Location coordinates are invalid. Please try again or leave them blank.", "error")
                return render_template("complaint_form.html", form=request.form)
            with get_db() as conn:
                tracking_id = generate_tracking_id(conn)
                priority = classify_priority(category, description)
                user_id = session.get("user_id")
                cur = conn.execute("""INSERT INTO complaints
                    (name,mobile,complaint,description,status,tracking_id,user_id,location,latitude,longitude,priority,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (name, mobile, category, description, "Submitted", tracking_id, user_id, location,
                     latitude, longitude, priority, now_iso(), now_iso()))
                complaint_id = cur.lastrowid
                conn.execute("INSERT INTO complaint_history(complaint_id,status,note,created_at) VALUES(?,?,?,?)",
                             (complaint_id, "Submitted", "Complaint submitted successfully.", now_iso()))
                conn.commit()
            flash("Your complaint has been registered successfully.", "success")
            return render_template("submitted.html", tracking_id=tracking_id, category=category)
    with get_db() as conn:
        current_user = conn.execute("SELECT full_name, mobile FROM users WHERE id=? AND role='user'", (session["user_id"],)).fetchone()
    default_form = {"name": current_user["full_name"] if current_user else session.get("full_name", ""),
                    "mobile": current_user["mobile"] if current_user else ""}
    return render_template("complaint_form.html", form=default_form)


@app.route("/track", methods=["GET", "POST"])
def track():
    tracking_id = request.values.get("tracking_id", "").strip().upper()
    complaint = None
    history = []
    searched = bool(tracking_id)
    if tracking_id:
        with get_db() as conn:
            complaint = conn.execute("SELECT * FROM complaints WHERE UPPER(tracking_id)=?", (tracking_id,)).fetchone()
            if complaint:
                history = conn.execute("SELECT status,note,created_at FROM complaint_history WHERE complaint_id=? ORDER BY id DESC",
                                        (complaint["id"],)).fetchall()
    if searched and not complaint:
        flash("No complaint was found for that tracking ID. Please check it and try again.", "error")
    return render_template("track.html", complaint=complaint, history=history, tracking_id=tracking_id)


@app.route("/dashboard")
@login_required("user")
def user_dashboard():
    with get_db() as conn:
        complaints = conn.execute("SELECT * FROM complaints WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    counts = {status: sum(1 for c in complaints if c["status"] == status) for status in STATUSES}
    return render_template("user_dashboard.html", complaints=complaints, counts=counts)


@app.route("/admin")
@app.route("/admin/dashboard")
@login_required("admin")
def admin_dashboard():
    search = request.args.get("search", "").strip()
    status = request.args.get("status", "").strip()
    category = request.args.get("category", "").strip()
    query = "SELECT * FROM complaints WHERE 1=1"
    params: list[object] = []
    if search:
        like = f"%{search}%"
        query += " AND (name LIKE ? OR mobile LIKE ? OR complaint LIKE ? OR description LIKE ? OR tracking_id LIKE ? OR location LIKE ?)"
        params.extend([like] * 6)
    if status in STATUSES:
        query += " AND status=?"
        params.append(status)
    if category in CATEGORIES:
        query += " AND complaint=?"
        params.append(category)
    query += " ORDER BY id DESC"
    with get_db() as conn:
        complaints = conn.execute(query, params).fetchall()
        all_rows = conn.execute("SELECT status,complaint FROM complaints").fetchall()
    counts = {s: sum(1 for c in all_rows if c["status"] == s) for s in STATUSES}
    category_counts = {c: sum(1 for row in all_rows if row["complaint"] == c) for c in CATEGORIES}
    total = len(all_rows)
    return render_template("admin.html", complaints=complaints, counts=counts,
                           category_counts=category_counts, total=total,
                           search=search, selected_status=status, selected_category=category)


@app.route("/admin/complaint/<int:complaint_id>")
@login_required("admin")
def admin_complaint_detail(complaint_id: int):
    complaint = get_complaint_or_404(complaint_id)
    with get_db() as conn:
        history = conn.execute("SELECT * FROM complaint_history WHERE complaint_id=? ORDER BY id DESC", (complaint_id,)).fetchall()
    return render_template("complaint_detail.html", complaint=complaint, history=history)


def send_sms_if_configured(mobile: str, message: str) -> bool:
    """Optional Twilio integration. Returns False when credentials are not configured."""
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    from_number = os.environ.get("TWILIO_FROM_NUMBER")
    if not (sid and token and from_number and mobile):
        return False
    try:
        from twilio.rest import Client  # optional dependency
        Client(sid, token).messages.create(body=message, from_=from_number, to=mobile)
        return True
    except Exception as exc:  # keep status updates working if the SMS provider is unavailable
        app.logger.warning("SMS notification could not be sent: %s", exc)
        return False


@app.route("/admin/complaint/<int:complaint_id>/status", methods=["POST"])
@login_required("admin")
def update_status(complaint_id: int):
    new_status = request.form.get("status", "").strip()
    note = request.form.get("note", "").strip()[:500]
    if new_status not in STATUSES:
        flash("Choose a valid status.", "error")
        return redirect(url_for("admin_complaint_detail", complaint_id=complaint_id))
    with get_db() as conn:
        complaint = conn.execute("SELECT * FROM complaints WHERE id=?", (complaint_id,)).fetchone()
        if not complaint:
            abort(404)
        timestamp = now_iso()
        note_text = note or f"Complaint status updated to {new_status}."
        conn.execute("UPDATE complaints SET status=?, updated_at=? WHERE id=?", (new_status, timestamp, complaint_id))
        conn.execute("INSERT INTO complaint_history(complaint_id,status,note,created_at) VALUES(?,?,?,?)",
                     (complaint_id, new_status, note_text, timestamp))
        conn.commit()
        mobile = complaint["mobile"]
        tracking_id = complaint["tracking_id"]
    sms_sent = send_sms_if_configured(mobile, f"AP Sachivalayam complaint {tracking_id} status: {new_status}.")
    if sms_sent:
        flash("Status updated and SMS notification sent.", "success")
    else:
        flash("Status updated. SMS is not configured; the update is visible in complaint tracking.", "success")
    return redirect(url_for("admin_complaint_detail", complaint_id=complaint_id))


@app.route("/admin/complaint/<int:complaint_id>/delete", methods=["POST"])
@login_required("admin")
def delete_complaint(complaint_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM complaint_history WHERE complaint_id=?", (complaint_id,))
        cur = conn.execute("DELETE FROM complaints WHERE id=?", (complaint_id,))
        conn.commit()
    flash("Complaint deleted." if cur.rowcount else "Complaint not found.", "success" if cur.rowcount else "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/export.csv")
@login_required("admin")
def export_csv():
    with get_db() as conn:
        rows = conn.execute("SELECT tracking_id,name,mobile,complaint,description,location,priority,status,created_at,updated_at FROM complaints ORDER BY id DESC").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Tracking ID", "Name", "Mobile", "Category", "Description", "Location", "Priority", "Status", "Created At", "Updated At"])
    for row in rows:
        writer.writerow(list(row))
    response = make_response("\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = "attachment; filename=complaint-report.csv"
    return response


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="You do not have permission to view this page."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="The page or complaint could not be found."), 404


init_db()

if __name__ == "__main__":
    # Debug is off by default to avoid exposing interactive tracebacks.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
