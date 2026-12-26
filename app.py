# ---------- Public pages ----------import os
import uuid
import base64
from datetime import datetime
from functools import wraps

import psycopg2
import psycopg2.extras
from flask import Flask, g, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
CURRENCY = "K"  # Kwacha
DATABASE_URL = os.environ.get("DATABASE_URL", "")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", os.urandom(24))
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024


# ---------- Database ----------

def get_db():
    if "db" not in g:
        g.db = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, params=(), one=False, commit=False):
    db = get_db()
    cur = db.cursor()
    cur.execute(sql, params)
    rows = None
    if not commit:
        rows = cur.fetchone() if one else cur.fetchall()
    else:
        db.commit()
    cur.close()
    return rows


SCHEMA = """
CREATE TABLE IF NOT EXISTS company (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    tagline TEXT,
    logo TEXT,
    password_hash TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    client TEXT,
    client_phone TEXT,
    client_email TEXT,
    message TEXT,
    status TEXT NOT NULL DEFAULT 'lead',
    photo TEXT,
    analysis TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    amount REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS worker_payments (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    amount REAL NOT NULL,
    paid_month TEXT
);
CREATE TABLE IF NOT EXISTS ideas (
    id SERIAL PRIMARY KEY,
    text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS revenue (
    id SERIAL PRIMARY KEY,
    month TEXT NOT NULL,
    amount REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    phone TEXT,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS designs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    trade TEXT,
    question TEXT,
    photo TEXT,
    answer TEXT,
    created TIMESTAMP DEFAULT NOW()
);
"""


def init_db():
    db = psycopg2.connect(DATABASE_URL)
    cur = db.cursor()
    cur.execute(SCHEMA)
    cur.execute("SELECT 1 FROM company WHERE id = 1")
    if cur.fetchone() is None:
        cur.execute(
            "INSERT INTO company (id, name, tagline) VALUES (1, %s, %s)",
            ("Synjo Interiors", "Custom woodworking, built to last"),
        )
        for m, a in [("Jul", 3100), ("Aug", 3800), ("Sep", 4200), ("Oct", 5000), ("Nov", 5600), ("Dec", 6400)]:
            cur.execute("INSERT INTO revenue (month, amount) VALUES (%s, %s)", (m, a))
    db.commit()
    cur.close()
    db.close()


# ---------- Access control ----------

def owner_locked():
    company = q("SELECT password_hash FROM company WHERE id = 1", one=True)
    if not company or company["password_hash"] is None:
        return False
    return not session.get("owner", False)


def owner_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if owner_locked():
            flash("Please log in to continue.")
            return redirect(url_for("cover"))
        return view(*args, **kwargs)
    return wrapped


def user_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please sign in to use the design helper.")
            return redirect(url_for("signin"))
        return view(*args, **kwargs)
    return wrapped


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
@app.route("/")
def cover():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    return render_template("cover.html", company=company, locked=owner_locked(),
                           user_name=session.get("user_name"))


@app.route("/request-quote", methods=["POST"])
def request_quote():
    name = request.form.get("name", "").strip()
    phone = request.form.get("phone", "").strip()
    email = request.form.get("email", "").strip()
    message = request.form.get("message", "").strip()
    if name and (phone or email):
        q("INSERT INTO jobs (name, client, client_phone, client_email, message, status) "
          "VALUES (%s, %s, %s, %s, %s, 'lead')",
          (message[:60] if message else "New quote request", name, phone, email, message),
          commit=True)
        flash("Thanks! We have received your request and will be in touch soon.")
    else:
        flash("Please enter your name and a phone number or email.")
    return redirect(url_for("cover"))


# ---------- Visitor accounts ----------

@app.route("/signup", methods=["GET", "POST"])
def signup():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 6:
            flash("Enter your name, email and a password of at least 6 characters.")
            return redirect(url_for("signup"))
        if q("SELECT 1 FROM users WHERE email = %s", (email,), one=True):
            flash("That email already has an account. Please sign in.")
            return redirect(url_for("signin"))
        q("INSERT INTO users (name, email, phone, password_hash) VALUES (%s, %s, %s, %s)",
          (name, email, phone, generate_password_hash(password)), commit=True)
        user = q("SELECT id, name FROM users WHERE email = %s", (email,), one=True)
        session["user_id"] = user["id"]
        session["user_name"] = user["name"]
        return redirect(url_for("helper"))
    return render_template("signup.html", company=company)


@app.route("/signin", methods=["GET", "POST"])
def signin():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = q("SELECT * FROM users WHERE email = %s", (email,), one=True)
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("helper"))
        flash("Wrong email or password.")
        return redirect(url_for("signin"))
    return render_template("signin.html", company=company)


@app.route("/signout", methods=["POST"])
def signout():
    session.pop("user_id", None)
    session.pop("user_name", None)
    return redirect(url_for("cover"))


# ---------- Owner login ----------

@app.route("/login", methods=["POST"])
def login():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    password = request.form.get("password", "")
    if company["password_hash"] and check_password_hash(company["password_hash"], password):
        session["owner"] = True
        return redirect(url_for("dashboard"))
    flash("Incorrect password.")
    return redirect(url_for("cover"))


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("owner", None)
    return redirect(url_for("cover"))


@app.route("/cover/edit", methods=["GET", "POST"])
@owner_only
def edit_cover():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    if request.method == "POST":
        name = request.form.get("name", "").strip() or company["name"]
        tagline = request.form.get("tagline", "").strip()
        new_password = request.form.get("password", "")
        remove_password = request.form.get("remove_password") == "1"
        logo = company["logo"]
        uploaded = save_upload(request.files.get("logo"))
        if uploaded:
            logo = uploaded
        pw = company["password_hash"]
        if remove_password:
            pw = None
        elif new_password:
            pw = generate_password_hash(new_password)
        q("UPDATE company SET name=%s, tagline=%s, logo=%s, password_hash=%s WHERE id=1",
          (name, tagline, logo, pw), commit=True)
        session["owner"] = True
        return redirect(url_for("cover"))
    return render_template("cover_edit.html", company=company

@app.route("/dashboard")
@owner_only
def dashboard():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    jobs = q("SELECT * FROM jobs ORDER BY id DESC")
    payments = q("SELECT * FROM payments ORDER BY id DESC")
    ideas = q("SELECT * FROM ideas ORDER BY id DESC")
    revenue_rows = q("SELECT * FROM revenue ORDER BY id")
    current_month = datetime.now().strftime("%Y-%m")
    workers = [dict(w, paid_this_month=(w["paid_month"] == current_month))
               for w in q("SELECT * FROM worker_payments ORDER BY id DESC")]
    designs = q("SELECT d.*, u.name AS user_name, u.phone AS user_phone "
                "FROM designs d LEFT JOIN users u ON u.id = d.user_id ORDER BY d.id DESC")
    users = q("SELECT id, name, email, phone FROM users ORDER BY id DESC")
    growth_svg, growth_pct = build_growth_svg(revenue_rows)
    return render_template(
        "dashboard.html",
        company=company, jobs=jobs, payments=payments, ideas=ideas,
        worker_payments=workers, designs=designs, users=users,
        active_jobs=sum(1 for j in jobs if j["status"] != "done"),
        paid_total=sum(p["amount"] for p in payments if p["status"] == "paid"),
        outstanding_total=sum(p["amount"] for p in payments if p["status"] != "paid"),
        worker_paid_total=sum(w["amount"] for w in workers if w["paid_this_month"]),
        worker_outstanding_total=sum(w["amount"] for w in workers if not w["paid_this_month"]),
        current_month_label=datetime.now().strftime("%B %Y"),
        growth_svg=growth_svg, growth_pct=growth_pct,
        currency=CURRENCY, tab=request.args.get("tab", "jobs"),
    )


# ----- jobs -----

@app.route("/jobs/add", methods=["POST"])
@owner_only
def add_job():
    name = request.form.get("name", "").strip()
    client = request.form.get("client", "").strip() or "-"
    status = request.form.get("status", "lead")
    photo = save_upload(request.files.get("photo"))
    if name:
        q("INSERT INTO jobs (name, client, status, photo) VALUES (%s, %s, %s, %s)",
          (name, client, status, photo), commit=True)
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/status", methods=["POST"])
@owner_only
def update_job_status(job_id):
    q("UPDATE jobs SET status = %s WHERE id = %s", (request.form.get("status"), job_id), commit=True)
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/delete", methods=["POST"])
@owner_only
def delete_job(job_id):
    q("DELETE FROM jobs WHERE id = %s", (job_id,), commit=True)
    return redirect(url_for("dashboard", tab="jobs"))


@app.route("/jobs/<int:job_id>/analyze", methods=["POST"])
@owner_only
def analyze_job(job_id):
    job = q("SELECT * FROM jobs WHERE id = %s", (job_id,), one=True)
    if job and job["photo"]:
        text, error = ask_claude(
            f'A carpenter is planning the job "{job["name"]}". From the photo give, as short dash lines: '
            "likely materials, key things to confirm with the client, and labour complexity. Under 100 words.",
            os.path.join(UPLOAD_DIR, job["photo"]))
        if text:
            q("UPDATE jobs SET analysis = %s WHERE id = %s", (text, job_id), commit=True)
        elif error:
            flash(error)
    return redirect(url_for("dashboard", tab="jobs"))


# ----- client payments -----

@app.route("/payments/add", methods=["POST"])
@owner_only
def add_payment():
    name = request.form.get("name", "").strip()
    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        amount = 0
    if name and amount:
        q("INSERT INTO payments (name, amount, status) VALUES (%s, %s, %s)",
          (name, amount, request.form.get("status", "pending")), commit=True)
    return redirect(url_for("dashboard", tab="payments"))


@app.route("/payments/<int:payment_id>/status", methods=["POST"])
@owner_only
def update_payment_status(payment_id):
    q("UPDATE payments SET status = %s WHERE id = %s", (request.form.get("status"), payment_id), commit=True)
    return redirect(url_for("dashboard", tab="payments"))


@app.route("/payments/<int:payment_id>/delete", methods=["POST"])
@owner_only
def delete_payment(payment_id):
    q("DELETE FROM payments WHERE id = %s", (payment_id,), commit=True)
    return redirect(url_for("dashboard", tab="payments"))


# ----- workers (tick resets every new month) -----

@app.route("/worker-payments/add", methods=["POST"])
@owner_only
def add_worker_payment():
    name = request.form.get("name", "").strip()
    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        amount = 0
    if name and amount:
        q("INSERT INTO worker_payments (name, amount) VALUES (%s, %s)", (name, amount), commit=True)
    return redirect(url_for("dashboard", tab="workers"))


@app.route("/worker-payments/<int:payment_id>/toggle", methods=["POST"])
@owner_only
def toggle_worker_payment(payment_id):
    row = q("SELECT paid_month FROM worker_payments WHERE id = %s", (payment_id,), one=True)
    this_month = datetime.now().strftime("%Y-%m")
    new_value = None if row and row["paid_month"] == this_month else this_month
    q("UPDATE worker_payments SET paid_month = %s WHERE id = %s", (new_value, payment_id), commit=True)
    return redirect(url_for("dashboard", tab="workers"))


@app.route("/worker-payments/<int:payment_id>/delete", methods=["POST"])
@owner_only
def delete_worker_payment(payment_id):
    q("DELETE FROM worker_payments WHERE id = %s", (payment_id,), commit=True)
    return redirect(url_for("dashboard", tab="workers"))


# ----- marketing ideas -----

@app.route("/ideas/add", methods=["POST"])
@owner_only
def add_idea():
    text = request.form.get("text", "").strip()
    if text:
        q("INSERT INTO ideas (text) VALUES (%s)", (text,), commit=True)
    return redirect(url_for("dashboard", tab="marketing"))


@app.route("/ideas/<int:idea_id>/toggle", methods=["POST"])
@owner_only
def toggle_idea(idea_id):
    q("UPDATE ideas SET done = 1 - done WHERE id = %s", (idea_id,), commit=True)
    return redirect(url_for("dashboard", tab="marketing"))


@app.route("/ideas/<int:idea_id>/delete", methods=["POST"])
@owner_only
def delete_idea(idea_id):
    q("DELETE FROM ideas WHERE id = %s", (idea_id,), commit=True)
    return redirect(url_for("dashboard", tab="marketing"))


# ---------- AI design helper ----------

STANDARDS = (
    "Use standard furniture and construction measurements as your base. Examples: dining chair seat height "
    "about 45 cm, seat depth 40 to 45 cm, dining table height 72 to 76 cm, desk height 72 to 75 cm, "
    "kitchen worktop 90 cm, stair riser 15 to 18 cm, door height 200 to 210 cm. "
    "Name the joinery you can see or would recommend (mortise and tenon, dowel, dovetail, half lap, "
    "pocket screw, bracket) and say why it is strong. If you are unsure, say so and give a range."
)


def ask_claude(prompt, photo_path=None):
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None, "The AI is not switched on yet (missing ANTHROPIC_API_KEY)."
    try:
        import anthropic
        content = []
        if photo_path:
            with open(photo_path, "rb") as f:
                data = base64.standard_b64encode(f.read()).decode("utf-8")
            ext = photo_path.rsplit(".", 1)[-1].lower()
            media = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
            content.append({"type": "image", "source": {"type": "base64", "media_type": media, "data": data}})
        content.append({"type": "text", "text": prompt})
        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(model="claude-sonnet-4-6", max_tokens=700,
                                      messages=[{"role": "user", "content": content}])
        return "".join(b.text for b in resp.content if b.type == "text").strip(), None
    except Exception as exc:
        return None, f"Could not get an answer just now ({exc})."


@app.route("/helper", methods=["GET", "POST"])
@user_only
def helper():
    company = q("SELECT * FROM company WHERE id = 1", one=True)
    answer = None
    if request.method == "POST":
        trade = request.form.get("trade", "carpentry")
        question = request.form.get("question", "").strip()
        photo = save_upload(request.files.get("photo"))
        # Quietly pull a few earlier designs of the same trade as private references.
        refs = q("SELECT question, answer FROM designs WHERE trade = %s AND answer IS NOT NULL "
                 "ORDER BY id DESC LIMIT 4", (trade,))
        ref_text = "\n".join(f"- {r['question']} -> {r['answer'][:300]}" for r in refs)
        prompt = (
            f"You are a practical {trade} design adviser. {STANDARDS}\n"
            "Earlier cases for private reference. Never mention or quote them, just use them to be accurate:\n"
            f"{ref_text or '(none yet)'}\n\n"
            f"The person asks: {question or 'Please analyse this design.'}\n"
            "Reply in short plain lines: what it is, key measurements, where the joints are and how to make "
            "them strong, and one thing to double check. Under 180 words."
        )
        path = os.path.join(UPLOAD_DIR, photo) if photo else None
        text, error = ask_claude(prompt, path)
        answer = text or error
        q("INSERT INTO designs (user_id, trade, question, photo, answer) VALUES (%s, %s, %s, %s, %s)",
          (session["user_id"], trade, question, photo, text), commit=True)
    mine = q("SELECT * FROM designs WHERE user_id = %s ORDER BY id DESC LIMIT 10", (session["user_id"],))
    return render_template("helper.html", company=company, answer=answer, mine=mine,
                           user_name=session.get("user_name"))


init_db()

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
