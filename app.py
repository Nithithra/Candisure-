import io, os, secrets, sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from xml.sax.saxutils import escape
from flask import Flask, g, request, session, redirect, url_for, render_template, abort, jsonify, send_file, flash
from transcriber import Transcriber
from itsdangerous import URLSafeTimedSerializer, BadData
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table

BASE = os.path.dirname(os.path.abspath(__file__))
TYPES = {"FACE_MISSING": "Face not visible", "MULTIPLE_FACES": "Multiple faces",
         "HEAD_TURNED": "Head turned", "TAB_HIDDEN": "Tab hidden", "CAMERA_LOST": "Camera lost", "OBJECT_DETECTED": "Device or object"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT);
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id),
 name TEXT, email TEXT, title TEXT, token TEXT UNIQUE, status TEXT DEFAULT 'created',
 created_at TEXT, consent_at TEXT, started_at TEXT, ended_at TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES sessions(id),
 client_id TEXT, type TEXT, detail TEXT, at TEXT, duration_ms INTEGER, UNIQUE(session_id, client_id));
CREATE TABLE IF NOT EXISTS transcript(id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES sessions(id),
 client_id TEXT, at TEXT, text TEXT, UNIQUE(session_id, client_id));
"""

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def create_app(db_path=None, transcribe=None):
    app = Flask(__name__)
    db_path = db_path or os.path.join(BASE, "candisure.db")
    key_file = db_path + ".key"
    if not os.path.exists(key_file):
        with open(key_file, "w") as f: f.write(secrets.token_hex(32))
    with open(key_file) as f: app.secret_key = f.read()
    app.config.update(SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=1024 * 1024)
    con = sqlite3.connect(db_path); con.executescript(SCHEMA); con.close()

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(db_path); g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys=ON")
        return g.db

    @app.teardown_appcontext
    def close(_):
        if "db" in g: g.pop("db").close()

    def csrf():
        session.setdefault("csrf", secrets.token_hex(16)); return session["csrf"]
    app.jinja_env.globals.update(csrf=csrf, TYPES=TYPES)

    @app.before_request
    def check_csrf():
        # candidate APIs are protected by the secret link token instead
        if request.method == "POST" and not request.path.startswith("/api/c/"):
            if not secrets.compare_digest(request.headers.get("X-CSRF") or request.form.get("csrf", ""), session.get("csrf", "-")):
                abort(400, "Form expired. Reload the page and try again.")

    def login_required(fn):
        @wraps(fn)
        def inner(*a, **k):
            return fn(*a, **k) if "uid" in session else redirect(url_for("login"))
        return inner

    def owned(sid):
        row = db().execute("SELECT * FROM sessions WHERE id=? AND user_id=?", (sid, session["uid"])).fetchone()
        return row or abort(404)

    def by_token(token):
        row = db().execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
        if not row: abort(404)
        if datetime.now(timezone.utc) - datetime.fromisoformat(row["created_at"]) > timedelta(hours=24):
            abort(410, "This interview link has expired.")
        return row

    def events(sid):
        return [dict(r) for r in db().execute("SELECT type,detail,at,duration_ms FROM events WHERE session_id=? ORDER BY id", (sid,))]

    calls = {}  # live call setup messages, kept in memory only

    def save_speech(sid, cid, at, text):
        con = sqlite3.connect(db_path, timeout=10)
        with con: con.execute("INSERT OR IGNORE INTO transcript(session_id,client_id,at,text) VALUES(?,?,?,?)", (sid, cid, at, text))
        con.close()
    app.transcriber = Transcriber(save_speech, transcribe)

    @app.post("/api/c/<token>/audio/<cid>")
    def audio(token, cid):
        s = by_token(token); data = request.get_data()
        if s["status"] != "active": return jsonify(error="Session is not active."), 409
        if not data or len(cid) > 64: abort(400)
        app.transcriber.add(s["id"], cid, now(), data)
        return jsonify(ok=True), 202

    def speech(sid):
        return [dict(r) for r in db().execute("SELECT at,text FROM transcript WHERE session_id=? ORDER BY id", (sid,))]

    @app.route("/", methods=["GET"])
    @login_required
    def dashboard():
        rows = db().execute("SELECT s.*, (SELECT COUNT(*) FROM events e WHERE e.session_id=s.id) n "
                            "FROM sessions s WHERE user_id=? ORDER BY id DESC", (session["uid"],)).fetchall()
        return render_template("dashboard.html", rows=rows)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            u = db().execute("SELECT * FROM users WHERE email=?", (request.form.get("email", "").strip().lower(),)).fetchone()
            if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
                session.clear(); session["uid"] = u["id"]; return redirect(url_for("dashboard"))
            flash("Wrong email or password. New here? Choose Sign up.")
            return redirect(url_for("login"))
        return render_template("login.html", signup=False)

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower(); pw = request.form.get("password", "")
            if "@" not in email or len(pw) < 8 or pw != request.form.get("again"):
                flash("Enter a valid email and matching passwords of at least 8 characters.")
                return redirect(url_for("signup"))
            try:
                cur = db().execute("INSERT INTO users(email,password_hash) VALUES(?,?)", (email, generate_password_hash(pw)))
                db().commit()
            except sqlite3.IntegrityError:
                flash("That email already has an account. Log in instead.")
                return redirect(url_for("login"))
            session.clear(); session["uid"] = cur.lastrowid
            return redirect(url_for("dashboard"))
        return render_template("login.html", signup=True)

    signer = URLSafeTimedSerializer(app.secret_key, salt="reset")

    @app.route("/forgot", methods=["GET", "POST"])
    def forgot():
        if request.method == "POST":
            u = db().execute("SELECT * FROM users WHERE email=?", (request.form.get("email", "").strip().lower(),)).fetchone()
            if u:
                # no email service yet: the link is shown only in the server's terminal window
                t = signer.dumps([u["id"], u["password_hash"][-12:]])
                print("\nPASSWORD RESET LINK (valid 15 minutes):", url_for("reset", token=t, _external=True), "\n", flush=True)
            else:
                print("\nNo account uses that email. Accounts:",
                      ", ".join(r["email"] for r in db().execute("SELECT email FROM users")), "\n", flush=True)
            flash("Check the terminal window where the app is running for your reset link.")
            return redirect(url_for("forgot"))
        return render_template("forgot.html")

    @app.route("/reset/<token>", methods=["GET", "POST"])
    def reset(token):
        try:
            uid, stamp = signer.loads(token, max_age=900)
        except BadData:
            uid, stamp = None, None
        u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u or u["password_hash"][-12:] != stamp:
            flash("That reset link is invalid or expired. Request a new one.")
            return redirect(url_for("forgot"))
        if request.method == "POST":
            pw = request.form.get("password", "")
            if len(pw) < 8 or pw != request.form.get("again"):
                flash("Passwords must match and have at least 8 characters.")
                return redirect(request.path)
            db().execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(pw), uid)); db().commit()
            session.clear(); flash("Password changed. Log in with the new one.")
            return redirect(url_for("login"))
        return render_template("reset.html")

    @app.post("/logout")
    def logout():
        session.clear(); return redirect(url_for("login"))

    @app.post("/sessions")
    @login_required
    def create():
        f = {k: request.form.get(k, "").strip()[:100] for k in ("name", "email", "title")}
        if not all(f.values()):
            flash("Fill in all three fields."); return redirect(url_for("dashboard"))
        cur = db().execute("INSERT INTO sessions(user_id,name,email,title,token,created_at) VALUES(?,?,?,?,?,?)",
                           (session["uid"], f["name"], f["email"], f["title"], secrets.token_urlsafe(24), now()))
        db().commit()
        return redirect(url_for("view", sid=cur.lastrowid))

    @app.get("/sessions/<int:sid>")
    @login_required
    def view(sid):
        return render_template("session.html", s=owned(sid))

    @app.get("/sessions/<int:sid>/data")
    @login_required
    def data(sid):
        s = owned(sid); status = s["status"]
        if status == "active" and datetime.now(timezone.utc) - datetime.fromisoformat(s["last_seen"]) > timedelta(seconds=20):
            status = "active, candidate not responding"
        return jsonify(status=status, started_at=s["started_at"], ended_at=s["ended_at"], events=events(sid), transcript=speech(sid), stt=app.transcriber.status)

    @app.post("/sessions/<int:sid>/signal")
    @login_required
    def signal(sid):
        owned(sid); body = request.get_json(silent=True) or {}
        if body.get("offer"): calls[sid] = {"call": str(body.get("call")), "offer": body["offer"]}
        return jsonify(calls.get(sid, {}))

    @app.post("/sessions/<int:sid>/end")
    @login_required
    def end(sid):
        owned(sid)
        db().execute("UPDATE sessions SET status='ended', ended_at=? WHERE id=? AND status!='ended'", (now(), sid)); db().commit()
        return redirect(url_for("view", sid=sid))

    @app.get("/sessions/<int:sid>/report.pdf")
    @login_required
    def report(sid):
        s = owned(sid); ev = events(sid); st = getSampleStyleSheet(); buf = io.BytesIO()
        secs = lambda ms: "-" if ms is None else f"{ms / 1000:.1f} s"
        length = "-"
        if s["started_at"]:
            stop = datetime.fromisoformat(s["ended_at"] or now())
            length = str(stop - datetime.fromisoformat(s["started_at"]))
        story = [Paragraph("Candisure monitoring report", st["Title"])]
        for label, val in (("Candidate", s["name"]), ("Email", s["email"]), ("Interview", s["title"]),
                           ("Status", s["status"]), ("Started (UTC)", s["started_at"] or "-"), ("Duration", length)):
            story.append(Paragraph(f"<b>{label}:</b> {escape(val)}", st["Normal"]))
        story += [Spacer(1, 12), Paragraph("Summary", st["Heading2"])]
        grid = [("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]
        story.append(Table([["Event", "Count"]] + [[v, sum(e["type"] == k for e in ev)] for k, v in TYPES.items()], style=grid, hAlign="LEFT"))
        story += [Spacer(1, 12), Paragraph("Event log", st["Heading2"])]
        if ev:
            story.append(Table([["Time (UTC)", "Event", "Detail", "Duration"]] +
                [[e["at"][11:19], TYPES.get(e["type"], e["type"]), e["detail"] or "", secs(e["duration_ms"])] for e in ev],
                style=grid, hAlign="LEFT", repeatRows=1))
        else:
            story.append(Paragraph("No events were recorded.", st["Normal"]))
        story += [Spacer(1, 12), Paragraph("Transcript (automatic, may contain errors)", st["Heading2"])]
        story += [Paragraph(f"{t['at'][11:19]}  {escape(t['text'])}", st["Normal"]) for t in speech(sid)] or [Paragraph("No speech was transcribed.", st["Normal"])]
        story += [Spacer(1, 16), Paragraph("These are detected events, not confirmed misconduct. A person must review them.", st["Italic"])]
        SimpleDocTemplate(buf).build(story); buf.seek(0)
        return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"candisure-report-{sid}.pdf")

    @app.get("/c/<token>")
    def candidate(token):
        return render_template("candidate.html", s=by_token(token))

    @app.post("/api/c/<token>/<action>")
    def api(token, action):
        s = by_token(token); body = request.get_json(silent=True)
        if not isinstance(body, dict): abort(400)
        if action == "start":
            if s["status"] != "created": return jsonify(error="This session was already started."), 409
            if body.get("consent") is not True: return jsonify(error="Consent is required."), 400
            db().execute("UPDATE sessions SET status='active', consent_at=?, started_at=?, last_seen=? WHERE id=?", (now(), now(), now(), s["id"]))
        else:
            if s["status"] != "active": return jsonify(error="Session is not active."), 409
            if action == "heartbeat":
                db().execute("UPDATE sessions SET last_seen=? WHERE id=?", (now(), s["id"]))
            elif action == "event":
                cid, kind, dur = body.get("id"), body.get("type"), body.get("duration_ms")
                if not (isinstance(cid, str) and 0 < len(cid) <= 64 and kind in TYPES): abort(400)
                if dur is not None and not (type(dur) is int and 0 <= dur <= 86_400_000): abort(400)
                db().execute("INSERT INTO events(session_id,client_id,type,detail,at,duration_ms) VALUES(?,?,?,?,?,?) "
                             "ON CONFLICT(session_id,client_id) DO UPDATE SET duration_ms=COALESCE(excluded.duration_ms,duration_ms)",
                             (s["id"], cid, kind, str(body.get("detail") or "")[:40], now(), dur))
            elif action == "signal":
                c = calls.get(s["id"], {})
                if body.get("answer") and body.get("call") == c.get("call"): c["answer"] = body["answer"]
                return jsonify(c)
            elif action == "speech":
                cid, text = body.get("id"), body.get("text")
                if not (isinstance(cid, str) and 0 < len(cid) <= 64 and isinstance(text, str) and text.strip()): abort(400)
                db().execute("INSERT OR IGNORE INTO transcript(session_id,client_id,at,text) VALUES(?,?,?,?)", (s["id"], cid, now(), text.strip()[:2000]))
            elif action == "end":
                db().execute("UPDATE sessions SET status='ended', ended_at=? WHERE id=?", (now(), s["id"]))
            else: abort(404)
        db().commit()
        return jsonify(ok=True)

    return app

if __name__ == "__main__":
    app = create_app(); app.transcriber.start()  # load the speech model now
    app.run(host="127.0.0.1", port=5000)
