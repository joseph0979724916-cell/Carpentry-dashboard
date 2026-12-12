import os
import sqlite3
import base64
import uuid
from flask import Flask, g, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "dashboard.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
CURRENCY = "K"  # Kwacha

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", os.urandom(24))
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8 MB upload cap


# ---------- Database helpers ----------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS company (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            name TEXT NOT NULL,
            tagline TEXT,
            logo TEXT,
            password_hash TEXT
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            client TEXT,
            status TEXT NOT NULL DEFAULT 'lead',
            photo TEXT,
            analysis TEXT
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS ideas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            done INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS revenue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            month TEXT NOT NULL,
            amount REAL NOT NULL
        );
        """
    )
    # Seed on first run only
    row = db.execute("SELECT 1 FROM company WHERE id = 1").fetchone()
    if row is None:
        db.execute(
            "INSERT INTO company (id, name, tagline, logo, password_hash) VALUES (1, ?, ?, NULL, NULL)",
            ("Your Carpentry Co.", "Custom woodworking, built to last"),
        )
        db.executemany(
            "INSERT INTO jobs (name, client, status) VALUES (?, ?, ?)",
            [
                ("Walnut dining table", "Sarah Monroe", "progress"),
                ("Custom kitchen cabinetry", "Reyes Family", "lead"),
                ("Backyard deck build", "Harborview B&B", "done"),
            ],
        )
        db.executemany(
            "INSERT INTO payments (name, amount, status) VALUES (?, ?, ?)",
            [
                ("Sarah Monroe - Deposit", 800, "paid"),
                ("Reyes Family - Quote deposit", 1200, "pending"),
                ("Harborview B&B - Final", 4600, "overdue"),
            ],
        )
        db.executemany(
            "INSERT INTO ideas (text, done) VALUES (?, ?)",
            [
                ("Post before/after shop photos on Instagram", 1),
                ("Offer a referral discount for repeat clients", 0),
                ("List on local home-improvement directories", 0),
            ],
        )
        db.executemany(
            "INSERT INTO revenue (month, amount) VALUES (?, ?)",
            [
                ("Jul", 3100), ("Aug", 3800), ("Sep", 4200),
                ("Oct", 5000), ("Nov", 5600), ("Dec", 6400),
            ],
        )
        db.commit()
    db.close()


# ---------- Access control ----------

def locked():
    """True if a password is set and this browser session hasn't unlocked it."""
    db = get_db()
    company = db.execute("SELECT * FROM company WHERE id = 1").fetchone()
    if company["password_hash"] is None:
        return False
    return not session.get("unlocked", False)


@app.before_request
def require_unlock():
    open_endpoints = {"cover", "login", "static"}
    if request.endpoint in open_endpoints:
        return None
    if locked():
        return redirect(url_for("cover"))


# ---------- Helpers ----------

def save_upload(file_storage):
    if not file_storage or file_storage.filename == "":
        return None
    ext = file_storage.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXT:
        return None
    filename = f"{uuid.uuid4().hex}.{ext}"
    file_storage.save(os.path.join(UPLOAD_DIR, filename))
    return filename


def build_growth_svg(revenue_rows):
    w, h, pad = 600, 220, 30
    values = [r["amount"] for r in revenue_rows] or [0]
    vmax = max(values) * 1.15 or 1
    n = len(values)
    step = (w - pad * 2) / max(n - 1, 1)
    pts = []
    for i, v in enumerate(values):
        x = pad + i * step
        y = h - pad - (v / vmax) * (h - pad * 2)
        pts.append((x, y))
    path_d = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(pts))
    area_d = path_d + f" L {pts[-1][0]:.1f},{h - pad} L {pts[0][0]:.1f},{h - pad} Z"
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="var(--accent)"/>' for x, y in pts)
    grid = "".join(
        f'<line x1="{pad}" y1="{pad + i * (h - pad * 2) / 3:.1f}" x2="{w - pad}" '
        f'y2="{pad + i * (h - pad * 2) / 3:.1f}" stroke="var(--border)" stroke-width="1"/>'
        for i in range(4)
    )
    trend_pct = 0
    if values[0]:
        trend_pct = round((values[-1] - values[0]) / values[0] * 100)
    svg = (
        f'<svg viewBox="0 0 {w} {h}" style="width:100%;height:auto;">'
        f"{grid}"
        f'<path d="{area_d}" fill="var(--accent-bg)" opacity="0.6"/>'
        f'<path d="{path_d}" fill="none" stroke="var(--accent)" stroke-width="2.5"/>'
        f"{dots}</svg>"
    )
    return svg, trend_pct


def analyze_photo(job_name, photo_path):
    """Ask Claude to suggest materials/requirements from a job photo.
    Requires ANTHROPIC_API_KEY to be set in the environment. Returns a
    plain-text suggestion, or a short explanation if it can't run.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None, "Set the ANTHROPIC_API_KEY environment variable to enable photo suggestions."
    try:
        import anthropic
    except ImportError:
        return None, "Install the 'anthropic' package (pip install anthropic) to enable this."

    try:
        with open(photo_path, "rb") as f:
            image_data = base64.standard_b64encode(f.read()).decode("utf-8")
        ext = photo_path.rsplit(".", 1)[-1].lower()
        media_type = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"

        client = anthropic.Anthropic(api_key=api_key)
        prompt = (
            f'You are a woodworking shop assistant. A carpenter is planning the job "{job_name}" '
            "and has attached a reference photo. In plain text with short dash-prefixed lines "
            "(no markdown headers), give:\n"
            "- Likely materials (wood species, hardware, finish)\n"
            "- Key requirements to confirm with the client (dimensions, joinery, placement)\n"
            "- Rough labor complexity: low, medium, or high\n"
            "Keep the whole answer under 100 words."
        )
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=300,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": media_type, "data": image_data},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return text.strip(), None
    except Exception as exc:  # pragma: no cover - surfaced to the user as a message
        return None, f"Couldn't get suggestions just now ({exc})."


# ---------- Routes: cover / login ----------

@app.route("/", methods=["GET"])
def cover():
    db = get_db()
    company = db.execute("SELECT * FROM company WHERE id = 1").fetchone()
    return render_template("cover.html", company=company, locked=locked())


@app.route("/login", methods=["POST"])
def login():
    db = get_db()
    company = db.execute("SELECT * FROM company WHERE id = 1").fetchone()
    password = request.form.get("password", "")
    if company["password_hash"] and check_password_hash(company["password_hash"], password):
        session["unlocked"] = True
        return redirect(url_for("dashboard"))
    flash("Incorrect password.")
    return redirect(url_for("cover"))


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("unlocked", None)
    return redirect(url_for("cover"))


@app.route("/cover/edit", methods=["GET", "POST"])
def edit_cover():
    db = get_db()
    company = db.execute("SELECT * FROM company WHERE id = 1").fetchone()
    if request.method == "POST":
        name = request.form.get("name", "").strip() or company["name"]
        tagline = request.form.get("tagline", "").strip()
        new_password = request.form.get("password", "")
        remove_password = request.form.get("remove_password") == "1"

        logo_filename = company["logo"]
        uploaded = save_upload(request.files.get("logo"))
        if uploaded:
            logo_filename = uploaded

        password_hash = company["password_hash"]
        if remove_password:
            password_hash = None
        elif new_password:
            password_hash = generate_password_hash(new_password)

        db.execute(
            "UPDATE company SET name = ?, tagline = ?, logo = ?, password_hash = ? WHERE id = 1",
            (name, tagline, logo_filename, password_hash),
        )
        db.commit()
        return redirect(url_for("cover"))
    return render_template("cover_edit.html", company=company)


# ---------- Routes: dashboard ----------

@app.route("/dashboard")
def dashboard():
    db = get_db()
    company = db.execute("SELECT * FROM company WHERE id = 1").fetchone()
    jobs = db.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()
    payments = db.execute("SELECT * FROM payments ORDER BY id DESC").fetchall()
    ideas = db.execute("SELECT * FROM ideas ORDER BY id DESC").fetchall()
    revenue_rows = db.execute("SELECT * FROM revenue ORDER BY id").fetchall()

    active_jobs = sum(1 for j in jobs if j["status"] != "done")
    paid_total = sum(p["amount"] for p in payments if p["status"] == "paid")
    outstanding_total = sum(p["amount"] for p in payments if p["status"] != "paid")
    growth_svg, growth_pct = build_growth_svg(revenue_rows)

    tab = request.args.get("tab", "jobs")

    return render_template(
        "dashboard.html",
        company=company,
        jobs=jobs,
        payments=payments,
        ideas=ideas,
        active_jobs=active_jobs,
        paid_total=paid_total,
        outstanding_total=outstanding_total,
        growth_svg=growth_svg,
        growth_pct=growth_pct,
        currency=CURRENCY,
        tab=tab,
    )


# ---------- Routes: jobs ----------

@app.route("/jobs/add", methods=["POST"])
def add_job():
    db = get_db()
    name = request.form.get("name", "").strip()
    client = request.form.get("client", "").strip() or "—"
    status = request.form.get("status", "lead")
    photo_filename = save_upload(request.files.get("photo"))
    if name:
        db.execute(
            "INSERT INTO jobs (name, client, status, photo) VALUES (?, ?, ?, ?)",
            (name, client, status, photo_filename),
        )
        db.commit()
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/status", methods=["POST"])
def update_job_status(job_id):
    db = get_db()
    db.execute("UPDATE jobs SET status = ? WHERE id = ?", (request.form.get("status"), job_id))
    db.commit()
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/delete", methods=["POST"])
def delete_job(job_id):
    db = get_db()
    db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    db.commit()
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/analyze", methods=["POST"])
def analyze_job(job_id):
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if job and job["photo"]:
        photo_path = os.path.join(UPLOAD_DIR, job["photo"])
        text, error = analyze_photo(job["name"], photo_path)
        if text:
            db.execute("UPDATE jobs SET analysis = ? WHERE id = ?", (text, job_id))
        elif error:
            flash(error)
        db.commit()
    return redirect(url_for("dashboard", tab="jobs"))


# ---------- Routes: payments ----------

@app.route("/payments/add", methods=["POST"])
def add_payment():
    db = get_db()
    name = request.form.get("name", "").strip()
    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        amount = 0
    status = request.form.get("status", "pending")
    if name and amount:
        db.execute("INSERT INTO payments (name, amount, status) VALUES (?, ?, ?)", (name, amount, status))
        db.commit()
    return redirect(url_for("dashboard", tab="payments"))


@app.route("/payments/<int:payment_id>/status", methods=["POST"])
def update_payment_status(payment_id):
    db = get_db()
    db.execute("UPDATE payments SET status = ? WHERE id = ?", (request.form.get("status"), payment_id))
    db.commit()
    return redirect(url_for("dashboard", tab="payments"))


@app.route("/payments/<int:payment_id>/delete", methods=["POST"])
def delete_payment(payment_id):
    db = get_db()
    db.execute("DELETE FROM payments WHERE id = ?", (payment_id,))
    db.commit()
    return redirect(url_for("dashboard", tab="payments"))


# ---------- Routes: marketing ideas ----------

@app.route("/ideas/add", methods=["POST"])
def add_idea():
    db = get_db()
    text = request.form.get("text", "").strip()
    if text:
        db.execute("INSERT INTO ideas (text, done) VALUES (?, 0)", (text,))
        db.commit()
    return redirect(url_for("dashboard", tab="marketing"))


@app.route("/ideas/<int:idea_id>/toggle", methods=["POST"])
def toggle_idea(idea_id):
    db = get_db()
    row = db.execute("SELECT done FROM ideas WHERE id = ?", (idea_id,)).fetchone()
    if row:
        db.execute("UPDATE ideas SET done = ? WHERE id = ?", (0 if row["done"] else 1, idea_id))
        db.commit()
    return redirect(url_for("dashboard", tab="marketing"))


@app.route("/ideas/<int:idea_id>/delete", methods=["POST"])
def delete_idea(idea_id):
    db = get_db()
    db.execute("DELETE FROM ideas WHERE id = ?", (idea_id,))
    db.commit()
    return redirect(url_for("dashboard", tab="marketing"))

init_db()
if __name__ == "__main__":
    
    app.run(debug=True, host="127.0.0.1", port=5000)
