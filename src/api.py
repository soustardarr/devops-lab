"""HTTP handlers independent of the server and telemetry backends."""
import json
from .store import Notes, StoreUnavailable

notes = Notes.from_env()
ROUTES = {"/notes", "/readyz", "/healthz"}


def handle(method, path, env):
    try:
        if path not in ROUTES:
            return 404, {"error": "Not found"}
        if method == "GET":
            if path == "/healthz":
                return 200, {"status": "ok"}
            if path == "/readyz":
                notes.ready()
                return 200, {"status": "ready"}
            return 200, notes.recent()
        if path != "/notes" or method != "POST":
            return 405, {"error": "Method not allowed"}
        if env.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
            return 415, {"error": "Expected application/json"}
        try:
            length = int(env.get("CONTENT_LENGTH") or "0")
            if length > 16384:
                return 413, {"error": "Request too large"}
            if length <= 0:
                return 400, {"error": "Empty request"}
            data = json.loads(env["wsgi.input"].read(length).decode("utf-8"))
            text = data.get("text") if isinstance(data, dict) else None
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500 or "\x00" in text:
                return 400, {"error": "Expected 1 to 500 characters"}
            text.encode("utf-8")
        except (ValueError, RecursionError):
            return 400, {"error": "Invalid JSON"}
        return 201, notes.create(text.strip())
    except StoreUnavailable:
        return 503, {"error": "Database unavailable"}
