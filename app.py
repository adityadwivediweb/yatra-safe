import hashlib
import os
import re
from flask import Flask, request, jsonify, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from google import genai
from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)

SYSTEM_PROMPT = (
    "You are Yatra Assistant, the friendly in-app travel assistant for Bharat YatraSafe, "
    "a smart, safe and sustainable tourism platform for travelling in India. "
    "Help with Indian destinations, itineraries, budgets, local guides, culture, food, "
    "weather, packing and travel safety. Keep replies concise, warm and practical. "
    "If the user is in an emergency or immediate danger, tell them to tap the SOS button "
    "or call 112 immediately before anything else."
)

# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    role TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT,
    password_hash TEXT NOT NULL,
    extra JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_role ON users (email, role);
CREATE TABLE IF NOT EXISTS guide_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    data JSONB NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS trips (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    data JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS reviews (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    name TEXT,
    rating INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS suggestions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    name TEXT,
    text TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sos_alerts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    maps_link TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);
"""
_tables_ready = False


def db():
    """Open a connection (one per request - right for serverless) and make sure tables exist."""
    global _tables_ready
    url = db_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Connect a Postgres database to the project first.")
    conn = psycopg.connect(url, row_factory=dict_row)
    if not _tables_ready:
        conn.execute(SCHEMA)
        conn.commit()
        _tables_ready = True
    return conn


# ---------------------------------------------------------------- helpers
def db_url():
    url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not url:
        # Vercel may add a prefix (e.g. STORAGE_DATABASE_URL) depending on the connection name
        for key in sorted(os.environ):
            if key.endswith("DATABASE_URL") or key.endswith("POSTGRES_URL"):
                if "UNPOOLED" not in key and "NON_POOLING" not in key:
                    url = os.environ[key]
                    break
    return url


def serializer():
    secret = os.environ.get("SECRET_KEY")
    if not secret:
        # No SECRET_KEY set: derive one from the private database URL (it contains the DB password)
        url = db_url()
        if not url:
            raise RuntimeError("Connect a Postgres database to the project first.")
        secret = hashlib.sha256(("yatra-secret:" + url).encode()).hexdigest()
    return URLSafeTimedSerializer(secret, salt="yatra-auth")


def make_token(user_id, role):
    return serializer().dumps({"uid": user_id, "role": role})


def current_user():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        return serializer().loads(header[7:], max_age=60 * 60 * 24 * 30)
    except (BadSignature, SignatureExpired):
        return None


def clean(value, limit):
    return str(value if value is not None else "").strip()[:limit]


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def small_json(value, limit=20000):
    """Accept a dict from the browser, but refuse anything oversized."""
    if not isinstance(value, dict):
        return {}
    if len(str(value)) > limit:
        raise ValueError("Submitted data is too large.")
    return value


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


@app.errorhandler(Exception)
def handle_error(exc):
    if isinstance(exc, HTTPException):
        return exc
    print("Server error:", repr(exc))
    if request.path.startswith("/api/"):
        if isinstance(exc, ValueError):
            return jsonify({"error": str(exc)}), 400
        if isinstance(exc, RuntimeError):
            return jsonify({"error": str(exc)}), 503
        return jsonify({"error": "Something went wrong on the server."}), 500
    raise exc


# ---------------------------------------------------------------- pages
@app.get("/")
def home():
    return send_from_directory(os.path.join(BASE_DIR, "public"), "index.html")


# ---------------------------------------------------------------- accounts
@app.post("/api/register")
def register():
    d = body()
    role = "Guide" if d.get("role") == "Guide" else "User"
    name = clean(d.get("name"), 100)
    email = clean(d.get("email"), 150).lower()
    phone = clean(d.get("phone"), 30)
    password = str(d.get("password") or "")
    if not name:
        return jsonify({"error": "Please enter your name."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    extra = small_json(d.get("extra"), 5000)

    with db() as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE email=%s AND role=%s", (email, role)
        ).fetchone()
        if exists:
            return jsonify({"error": "An account with this email already exists. Please sign in."}), 409
        conn.execute(
            "INSERT INTO users (role, name, email, phone, password_hash, extra) VALUES (%s,%s,%s,%s,%s,%s)",
            (role, name, email, phone, generate_password_hash(password), Json(extra)),
        )
    return jsonify({"ok": True}), 201


@app.post("/api/login")
def login():
    d = body()
    role = "Guide" if d.get("role") == "Guide" else "User"
    email = clean(d.get("email"), 150).lower()
    password = str(d.get("password") or "")
    with db() as conn:
        user = conn.execute(
            "SELECT id, role, name, email, password_hash FROM users WHERE email=%s AND role=%s",
            (email, role),
        ).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Incorrect email or password."}), 401
    return jsonify({
        "token": make_token(user["id"], user["role"]),
        "user": {"id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"]},
    })


# ---------------------------------------------------------------- guide profile
@app.get("/api/guide-profile")
def get_guide_profile():
    u = current_user()
    if not u or u.get("role") != "Guide":
        return jsonify({"error": "Please sign in as a guide."}), 401
    with db() as conn:
        row = conn.execute("SELECT data FROM guide_profiles WHERE user_id=%s", (u["uid"],)).fetchone()
    return jsonify({"profile": row["data"] if row else None})


@app.post("/api/guide-profile")
def save_guide_profile():
    u = current_user()
    if not u or u.get("role") != "Guide":
        return jsonify({"error": "Please sign in as a guide to save your profile."}), 401
    data = small_json(body())
    with db() as conn:
        conn.execute(
            "INSERT INTO guide_profiles (user_id, data) VALUES (%s,%s) "
            "ON CONFLICT (user_id) DO UPDATE SET data=EXCLUDED.data, updated_at=now()",
            (u["uid"], Json(data)),
        )
    return jsonify({"ok": True})


# ---------------------------------------------------------------- trips
@app.post("/api/trips")
def save_trip():
    u = current_user()
    data = small_json(body())
    if not clean(data.get("destination"), 200):
        return jsonify({"error": "Destination is required."}), 400
    with db() as conn:
        conn.execute(
            "INSERT INTO trips (user_id, data) VALUES (%s,%s)",
            (u["uid"] if u else None, Json(data)),
        )
    return jsonify({"ok": True}), 201


@app.get("/api/trips")
def my_trips():
    u = current_user()
    if not u:
        return jsonify({"error": "Please sign in."}), 401
    with db() as conn:
        rows = conn.execute(
            "SELECT id, data, created_at FROM trips WHERE user_id=%s ORDER BY id DESC LIMIT 50",
            (u["uid"],),
        ).fetchall()
    return jsonify({"trips": rows})


# ---------------------------------------------------------------- reviews & suggestions
@app.post("/api/reviews")
def add_review():
    u = current_user()
    d = body()
    try:
        rating = int(d.get("rating"))
    except (TypeError, ValueError):
        rating = 0
    text = clean(d.get("text"), 2000)
    if rating < 1 or rating > 5:
        return jsonify({"error": "Please choose a rating from 1 to 5 stars."}), 400
    if not text:
        return jsonify({"error": "Please write your review."}), 400
    with db() as conn:
        conn.execute(
            "INSERT INTO reviews (user_id, name, rating, text) VALUES (%s,%s,%s,%s)",
            (u["uid"] if u else None, clean(d.get("name"), 100) or "Traveller", rating, text),
        )
    return jsonify({"ok": True}), 201


@app.get("/api/reviews")
def list_reviews():
    with db() as conn:
        rows = conn.execute(
            "SELECT name, rating, text, created_at FROM reviews ORDER BY id DESC LIMIT 30"
        ).fetchall()
    return jsonify({"reviews": rows})


@app.post("/api/suggestions")
def add_suggestion():
    u = current_user()
    d = body()
    text = clean(d.get("text"), 2000)
    if not text:
        return jsonify({"error": "Please write a suggestion first."}), 400
    with db() as conn:
        conn.execute(
            "INSERT INTO suggestions (user_id, name, text) VALUES (%s,%s,%s)",
            (u["uid"] if u else None, clean(d.get("name"), 100) or "Traveller", text),
        )
    return jsonify({"ok": True}), 201


# ---------------------------------------------------------------- SOS
@app.post("/api/sos")
def add_sos():
    u = current_user()
    d = body()
    try:
        lat, lon = float(d.get("lat")), float(d.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Location is required."}), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({"error": "Invalid location."}), 400
    link = f"https://maps.google.com/?q={lat},{lon}"
    with db() as conn:
        conn.execute(
            "INSERT INTO sos_alerts (user_id, lat, lon, maps_link) VALUES (%s,%s,%s,%s)",
            (u["uid"] if u else None, lat, lon, link),
        )
    return jsonify({"ok": True}), 201


# ---------------------------------------------------------------- admin (view stored data)
ADMIN_QUERIES = {
    "users": "SELECT id, role, name, email, phone, extra, created_at FROM users ORDER BY id DESC LIMIT 200",
    "guide_profiles": "SELECT * FROM guide_profiles ORDER BY updated_at DESC LIMIT 200",
    "trips": "SELECT * FROM trips ORDER BY id DESC LIMIT 200",
    "reviews": "SELECT * FROM reviews ORDER BY id DESC LIMIT 200",
    "suggestions": "SELECT * FROM suggestions ORDER BY id DESC LIMIT 200",
    "sos_alerts": "SELECT * FROM sos_alerts ORDER BY id DESC LIMIT 200",
}


@app.get("/api/admin/<table>")
def admin_view(table):
    key = os.environ.get("ADMIN_KEY")
    if not key or request.headers.get("X-Admin-Key") != key:
        return jsonify({"error": "Not allowed."}), 403
    query = ADMIN_QUERIES.get(table)
    if not query:
        return jsonify({"error": "Unknown table."}), 404
    with db() as conn:
        rows = conn.execute(query).fetchall()
    return jsonify({"rows": rows})


# ---------------------------------------------------------------- chatbot
def get_client():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set. Add it to your environment before starting the server.")
    return genai.Client(api_key=api_key)


@app.post("/api/chat")
def chat():
    try:
        payload = request.get_json(silent=True) or {}
        message = str(payload.get("message", "")).strip()
        history = payload.get("history", [])
        if not message:
            return jsonify({"error": "Message is required."}), 400
        if not isinstance(history, list):
            history = []

        transcript = []
        for item in history[-12:]:
            if isinstance(item, dict):
                role = "Assistant" if item.get("role") == "assistant" else "User"
                content = str(item.get("content", "")).strip()
                if content:
                    transcript.append(f"{role}: {content}")
        transcript.append(f"User: {message}")

        prompt = SYSTEM_PROMPT + "\n\nConversation:\n" + "\n".join(transcript) + "\nAssistant:"
        client = get_client()
        response = client.models.generate_content(
            model=os.environ.get("GEMINI_MODEL", "gemini-3.6-flash"),
            contents=prompt,
        )
        reply = (getattr(response, "text", None) or "").strip()
        if not reply:
            return jsonify({"error": "Gemini returned an empty response."}), 502
        return jsonify({"reply": reply})
    except Exception as exc:
        print("Gemini error:", repr(exc))
        return jsonify({"error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
