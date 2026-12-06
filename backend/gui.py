#!/usr/bin/env python3
"""SERAPH Z SLIM local API and web interface."""
import json
import sys
import threading
import webbrowser
import uuid
import re
import os
import sqlite3
import secrets
import hashlib
import hmac
from http.cookies import SimpleCookie
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
LANGUAGE_MODEL = ROOT / "language_model"
sys.path.insert(0, str(LANGUAGE_MODEL))

from knowledge import KnowledgeEngine
from azure_knowledge import AzureKnowledgeEngine
from ollama_engine import OllamaEngine, DEFAULT_MODEL
from chat import auto_learn_text, make_memory_context, MAX_KNOWLEDGE_RESULTS

HOST, PORT = "127.0.0.1", 8765
AUTH_DB = ROOT / "accounts.sqlite3"
COOKIE_NAME = "ab_session"
COOKIE_SECURE = os.environ.get("AB_COOKIE_SECURE", "0") == "1"
ALLOWED_WEB_ORIGIN = "https://mygame77.github.io"
AUTH_SESSIONS = {}
AUTH_LOCK = threading.Lock()
LOGIN_ATTEMPTS = {}
brain = OllamaEngine(model=DEFAULT_MODEL)
# Pin the GUI to the user's exact 1.5B model; never fall back to larger models.
try:
    _available_models = brain.list_models()
    _preferred_model = next((name for name in _available_models
                             if name.split(":", 1)[0] == DEFAULT_MODEL), None)
    if _preferred_model:
        brain.model = _preferred_model
except RuntimeError:
    pass
USERS_DIR = ROOT / "user_data"
USERS_DIR.mkdir(exist_ok=True)
knowledge = AzureKnowledgeEngine()
brain_lock = threading.Lock()
HISTORY_FILE = ROOT / "chat_history.json"
history_lock = threading.Lock()
brain_histories = {}


def clean_username(value):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.strip().split())
    if not 2 <= len(value) <= 24 or not re.fullmatch(r"[A-Za-z0-9 _.-]+", value):
        return ""
    return value



def auth_db():
    con = sqlite3.connect(AUTH_DB, timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY COLLATE NOCASE, salt BLOB NOT NULL, password_hash BLOB NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL)")
    return con


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)


def create_account(username, password):
    username = clean_username(username)
    if not username:
        raise ValueError("Username must be 2–24 letters, numbers, spaces, . _ or -.")
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        raise ValueError("Password must be 8–128 characters.")
    salt = secrets.token_bytes(16)
    digest = password_hash(password, salt)
    con = auth_db()
    try:
        count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        con.execute("INSERT INTO users(username,salt,password_hash,is_admin,created) VALUES(?,?,?,?,?)",
                    (username, salt, digest, 1 if count == 0 else 0, datetime.now().astimezone().isoformat(timespec="seconds")))
        con.commit()
        try: AUTH_DB.chmod(0o600)
        except OSError: pass
    finally:
        con.close()
    return username


def verify_account(username, password):
    if not isinstance(username, str) or not isinstance(password, str): return None
    con = auth_db()
    try:
        row = con.execute("SELECT username,salt,password_hash,is_admin FROM users WHERE username=?", (username.strip(),)).fetchone()
    finally: con.close()
    if not row: return None
    return (row[0], bool(row[3])) if hmac.compare_digest(password_hash(password, row[1]), row[2]) else None


def auth_is_admin(username):
    con = auth_db()
    try:
        row = con.execute("SELECT is_admin FROM users WHERE username=?", (username,)).fetchone()
        return bool(row and row[0])
    finally: con.close()


def user_key(username):
    return re.sub(r"[^a-z0-9_-]+", "_", username.casefold()).strip("_")[:32]


def user_history_file(username):
    return USERS_DIR / user_key(username) / "chat_history.json"


def load_user_history(username):
    path = user_history_file(username)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_user_history(username, sessions):
    path = user_history_file(username)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(sessions, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def personal_knowledge(username):
    return KnowledgeEngine(user_history_file(username).parent / "memories.json")


def load_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_history(sessions):
    temporary = HISTORY_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(sessions, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(HISTORY_FILE)


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "SeraphZSlim/1.0"

    def log_message(self, fmt, *args):
        print("[AB-GUI] " + (fmt % args))

    def send_json(self, payload, status=200):
        body = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def send_cors_headers(self):
        if self.headers.get("Origin") == ALLOWED_WEB_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ALLOWED_WEB_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        if self.headers.get("Origin") != ALLOWED_WEB_ORIGIN:
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(204)
        self.send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def request_is_https(self):
        if COOKIE_SECURE or self.headers.get("X-Forwarded-Proto", "").lower() == "https":
            return True
        try:
            return json.loads(self.headers.get("Cf-Visitor", "{}")).get("scheme") == "https"
        except (ValueError, AttributeError):
            return False

    def set_cookie(self, token):
        value = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"
        if self.request_is_https(): value += "; Secure"
        self.send_header("Set-Cookie", value)

    def clear_cookie(self):
        value = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        if self.request_is_https(): value += "; Secure"
        self.send_header("Set-Cookie", value)

    def current_account(self):
        authorization = self.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            token = authorization[7:].strip()
            if token:
                with AUTH_LOCK:
                    account = AUTH_SESSIONS.get(token)
                if account:
                    return account
        cookie = SimpleCookie()
        try: cookie.load(self.headers.get("Cookie", ""))
        except Exception: return None
        morsel = cookie.get(COOKIE_NAME)
        if not morsel: return None
        with AUTH_LOCK: return AUTH_SESSIONS.get(morsel.value)

    def require_account(self):
        account = self.current_account()
        if not account:
            self.send_json({"error": "Please sign in to continue.", "auth": False}, 401)
            return None
        self.auth_user, self.auth_admin = account
        return account

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/":
            page = (ROOT / "gui.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        if route == "/api/status":
            try:
                models = brain.list_models()
                self.send_json({
                    "online": any(name.split(":", 1)[0] == DEFAULT_MODEL for name in models),
                    "model": brain.model,
                    "facts": knowledge.count_facts(),
                    "memories": knowledge.count_memories(),
                    "rules": len(knowledge.list_rules()),
                    "filters": len(knowledge.list_filters()),
                })
            except Exception as exc:
                self.send_json({"online": False, "model": brain.model, "error": str(exc)}, 503)
            return
        if route == "/api/me":
            account = self.current_account()
            self.send_json({"authenticated": bool(account), "username": account[0] if account else "", "admin": account[1] if account else False})
            return
        if route not in ("/", "/api/status"):
            if not self.require_account(): return
        if route == "/api/history":
            username = self.auth_user
            with history_lock:
                sessions = load_user_history(username)
            summaries = [{"id": s["id"], "title": s.get("title", "New conversation"),
                          "updated": s.get("updated", ""), "count": len(s.get("messages", []))}
                         for s in reversed(sessions)]
            self.send_json({"sessions": summaries})
            return
        if route.startswith("/api/history/"):
            parts = urlparse(self.path)
            username = self.auth_user
            session_id = route.rsplit("/", 1)[-1]
            with history_lock:
                session = next((s for s in load_user_history(username) if s.get("id") == session_id), None)
            if session:
                self.send_json(session)
            else:
                self.send_json({"error": "Conversation not found."}, 404)
            return
        if route == "/api/knowledge":
            if not self.auth_admin:
                self.send_json({"error": "Administrator access required."}, 403); return
            records = knowledge.list_records()
            self.send_json({"facts": knowledge.count_facts(), "memories": knowledge.count_memories(),
                            "records": [{"id": rid, "topic": topic, "content": content}
                                        for rid, topic, content in records]})
            return
        self.send_json({"error": "Not found"}, 404)

    def do_POST(self):
        route = urlparse(self.path).path
        origin = self.headers.get("Origin")
        if origin:
            origin_host = urlparse(origin).netloc.lower()
            request_host = self.headers.get("Host", "").lower()
            if origin != ALLOWED_WEB_ORIGIN and (not origin_host or origin_host != request_host):
                self.send_json({"error": "Cross-origin request blocked."}, 403)
                return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 20000:
                self.send_json({"error": "Message too large."}, 413)
                return
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self.send_json({"error": "Invalid request."}, 400)
            return

        if route == "/api/register":
            peer = self.headers.get("CF-Connecting-IP", self.client_address[0])
            now = __import__("time").time()
            attempts = [t for t in LOGIN_ATTEMPTS.get("register:" + peer, []) if now - t < 3600]
            if len(attempts) >= 5:
                self.send_json({"error": "Too many account creations from this connection. Try again later."}, 429); return
            attempts.append(now); LOGIN_ATTEMPTS["register:" + peer] = attempts
            con = auth_db()
            try:
                account_count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            finally:
                con.close()
            if account_count == 0 and self.client_address[0] not in ("127.0.0.1", "::1"):
                self.send_json({"error": "Create the first administrator account on the host computer first."}, 403); return
            if account_count >= 50:
                self.send_json({"error": "This server has reached its account limit."}, 403); return
            try:
                username = create_account(data.get("username"), data.get("password"))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400); return
            except sqlite3.IntegrityError:
                self.send_json({"error": "That username is already registered."}, 409); return
            token = secrets.token_urlsafe(32)
            admin = auth_is_admin(username)
            with AUTH_LOCK: AUTH_SESSIONS[token] = (username, admin)
            body = json_bytes({"ok": True, "username": username, "admin": admin, "token": token})
            self.send_response(201); self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store")
            self.set_cookie(token); self.send_cors_headers(); self.end_headers(); self.wfile.write(body); return

        if route == "/api/login":
            peer = self.headers.get("CF-Connecting-IP", self.client_address[0])
            now = __import__("time").time()
            attempts = [t for t in LOGIN_ATTEMPTS.get(peer, []) if now - t < 300]
            if len(attempts) >= 10:
                self.send_json({"error": "Too many sign-in attempts. Wait five minutes."}, 429); return
            account = verify_account(data.get("username"), data.get("password"))
            if not account:
                attempts.append(now); LOGIN_ATTEMPTS[peer] = attempts
                self.send_json({"error": "Incorrect username or password."}, 401); return
            LOGIN_ATTEMPTS.pop(peer, None)
            token = secrets.token_urlsafe(32)
            with AUTH_LOCK: AUTH_SESSIONS[token] = account
            body = json_bytes({"ok": True, "username": account[0], "admin": account[1], "token": token})
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store")
            self.set_cookie(token); self.send_cors_headers(); self.end_headers(); self.wfile.write(body); return

        if route == "/api/logout":
            cookie = SimpleCookie()
            try: cookie.load(self.headers.get("Cookie", ""))
            except Exception: pass
            morsel = cookie.get(COOKIE_NAME)
            authorization = self.headers.get("Authorization", "")
            token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
            if morsel or token:
                with AUTH_LOCK:
                    if morsel: AUTH_SESSIONS.pop(morsel.value, None)
                    if token: AUTH_SESSIONS.pop(token, None)
            body = json_bytes({"ok": True}); self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store"); self.clear_cookie(); self.send_cors_headers(); self.end_headers(); self.wfile.write(body); return

        if route == "/api/me":
            account = self.current_account()
            self.send_json({"authenticated": bool(account), "username": account[0] if account else "", "admin": account[1] if account else False}); return

        if not self.require_account(): return
        username = self.auth_user

        if route == "/api/new-session":
            session = {"id": uuid.uuid4().hex, "title": "New conversation",
                       "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                       "updated": datetime.now().astimezone().isoformat(timespec="seconds"),
                       "messages": []}
            with history_lock:
                sessions = load_user_history(username)
                sessions.append(session)
                save_user_history(username, sessions)
            with brain_lock:
                brain_histories[(username.casefold(), session["id"])] = []
                brain.reset_history()
            self.send_json({"ok": True, "session": session})
            return

        if route == "/api/history/delete":
            session_id = data.get("session_id")
            if not isinstance(session_id, str) or not session_id.strip():
                self.send_json({"error": "A conversation ID is required."}, 400)
                return
            with history_lock:
                sessions = load_user_history(username)
                remaining = [s for s in sessions if s.get("id") != session_id]
                if len(remaining) == len(sessions):
                    self.send_json({"error": "Conversation not found."}, 404)
                    return
                save_user_history(username, remaining)
            with brain_lock:
                brain_histories.pop((username.casefold(), session_id), None)
            self.send_json({"ok": True})
            return

        if route == "/api/clear":
            if not self.auth_admin:
                self.send_json({"error": "Administrator access required."}, 403); return
            with brain_lock:
                brain.reset_history()
            self.send_json({"ok": True})
            return

        if route == "/api/chat":
            prompt = data.get("message", "")
            if not isinstance(prompt, str) or not prompt.strip():
                self.send_json({"error": "Type a message first."}, 400)
                return
            prompt = prompt.strip()
            if len(prompt) > 12000:
                self.send_json({"error": "Keep messages under 12,000 characters."}, 400)
                return
            session_id = data.get("session_id")
            if not isinstance(session_id, str) or not session_id:
                session_id = uuid.uuid4().hex
            personal = personal_knowledge(username)
            try:
                with brain_lock:
                    brain.history = list(brain_histories.get((username.casefold(), session_id), []))
                    blocked = knowledge.blocked_match(prompt)
                    if blocked:
                        self.send_json({"error": f"That message matches the active Knowledge filter '{blocked}'."}, 400)
                        return
                    learned = auto_learn_text(prompt, personal)
                    azure_facts = knowledge.search(prompt, limit=MAX_KNOWLEDGE_RESULTS)
                    personal_facts = personal.search(prompt, limit=max(0, MAX_KNOWLEDGE_RESULTS - len(azure_facts)))
                    context = make_memory_context(azure_facts + personal_facts)
                    rules = knowledge.rules_context()
                    if rules:
                        context = "Knowledge answer rules (follow when relevant):\n" + rules + "\n\n" + context
                    answer = brain.respond(prompt, knowledge_context=context)
                    brain_histories[(username.casefold(), session_id)] = list(brain.history)
                now = datetime.now().astimezone().isoformat(timespec="seconds")
                with history_lock:
                    sessions = load_user_history(username)
                    session = next((s for s in sessions if s.get("id") == session_id), None)
                    if session is None:
                        session = {"id": session_id, "title": prompt[:48], "created": now,
                                   "updated": now, "messages": []}
                        sessions.append(session)
                    if not session.get("messages"):
                        session["title"] = prompt[:48]
                    session.setdefault("messages", []).extend([
                        {"role": "user", "text": prompt, "time": now},
                        {"role": "assistant", "text": answer, "time": now},
                    ])
                    session["updated"] = now
                    save_user_history(username, sessions)
                self.send_json({"answer": answer, "learned": len(learned), "session_id": session_id})
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
            return
        if route == "/api/forget":
            self.send_json({"error": "Knowledge deletion is disabled in the GUI."}, 403)
            return
        self.send_json({"error": "Not found"}, 404)


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print("SERAPH Z SLIM // CYBERPUNK INTERFACE")
    print(f"Local address: {url}")
    print(f"Model: {DEFAULT_MODEL}")
    print("Keep this terminal open while using the GUI. Ctrl+C stops it.")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSERAPH Z SLIM GUI stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
