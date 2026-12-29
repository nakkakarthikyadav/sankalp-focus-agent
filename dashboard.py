"""Local-only worksheet dashboard. Run this module to try a separate sample DB."""

import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import db
import study

ASSETS = Path(__file__).with_name("web")


def sample(uid):
    key = study.create(uid, "Newton’s laws of motion", study.SAMPLE)
    db.retire_timers()
    db.log_focus_session("Physics", 25, key)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # Paths contain a private capability. Do not put them in access logs.
        pass

    def send(self, payload, mime="application/json", status=200):
        if mime == "application/json":
            payload = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("Content-Length", str(len(payload)))
        if mime.startswith("text/markdown"):
            self.send_header("Content-Disposition", 'attachment; filename="SankalpFocus.md"')
        self.end_headers()
        self.wfile.write(payload)

    def route(self):
        if self.headers.get("Host") == self.server.host and self.path.startswith(
            self.server.prefix
        ):
            return self.path[len(self.server.prefix) :]
        return None

    def state(self):
        uid = self.server.uid
        sheet = study.current(uid)
        self.send(
            dict(
                sheet=sheet,
                demo=self.server.demo,
                timer=db.active_timer(sheet["id"]) if sheet else None,
            )
        )

    def do_GET(self):
        route = self.route()
        files = {
            "": ("index.html", "text/html"),
            "style.css": ("style.css", "text/css"),
            "api.js": ("api.js", "text/javascript"),
            "app.js": ("app.js", "text/javascript"),
            "hill.svg": ("hill.svg", "image/svg+xml"),
            "chevron.svg": ("chevron.svg", "image/svg+xml"),
        }
        if route in files:
            name, mime = files[route]
            self.send((ASSETS / name).read_bytes(), mime + "; charset=utf-8")
        elif route == "state":
            self.state()
        elif route == "notes" and (data := study.current(self.server.uid)):
            self.send(study.export(data).encode(), "text/markdown; charset=utf-8")
        else:
            self.send({}, status=404)

    def recording(self, samples):
        if self.server.demo or self.headers.get("Content-Type") != "application/octet-stream":
            return self.send({}, status=403)
        uid = self.server.uid
        key = self.headers.get("X-Question")
        data = study.current(uid)
        if not data or data["key"] != key or not data["next"]:
            return self.send(
                {"error": "Question changed. Record again for the new question."}, status=409
            )
        size = len(samples)
        if not 8000 <= size <= 960000 or size % 2:
            return self.send({"error": "Record a short phrase of up to 30 seconds."}, status=400)
        if not self.server.voice_lock.acquire(blocking=False):
            return self.send({"error": "Another recording is being processed."}, status=429)
        try:
            from sarvam_suite import transcribe_recording

            text = transcribe_recording(samples)
        except Exception:
            return self.send(
                {"error": "Transcription unavailable. Retry or type your answer."}, status=502
            )
        finally:
            self.server.voice_lock.release()
        if not text:
            return self.send({"error": "No words detected. Try recording again."}, status=422)
        if study.current(uid)["key"] != key:
            return self.send({"error": "Question changed. Please start again."}, status=409)
        self.send({"text": text})

    def do_POST(self):
        # Windows may reset a connection if the server closes it with unread input.
        # Consume a bounded body before returning any validation errors.
        self.connection.settimeout(10)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 1024 * 1024:
                return self.send({"error": "Payload too large."}, status=413)
            payload = self.rfile.read(size)
            if len(payload) != size:
                raise ValueError
        except (ValueError, TimeoutError):
            return self.send({"error": "Invalid upload."}, status=400)
        route = self.route()
        if not route or self.headers.get("Origin") != "http://" + self.server.host:
            return self.send({}, status=403)
        if route == "transcribe":
            return self.recording(payload)
        if self.headers.get("Content-Type") != "application/json":
            return self.send({}, status=403)
        uid = self.server.uid
        try:
            if not 0 < size <= 32000:
                raise ValueError("Invalid request length.")
            body = json.loads(payload)
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if route == "save":
                study.change(uid, body.get("key"), body.get("answer"))
            elif route == "coach":
                study.coach(uid, body.get("coach"))
            elif route == "prefer":
                study.prefer(uid, body.get("key"), body.get("tip"))
            elif route == "sample" and self.server.demo:
                sample(uid)
            elif route == "tip" and body.get("tip") in study.RESCUE:
                data = study.current(uid)
                if not data or data["key"] != body.get("key") or not data["next"]:
                    raise study.Stale("Question changed. Choose a hint again.")
                action = body["tip"]
                if action == "translate":
                    if self.server.demo:
                        tip = study.TELUGU_SAMPLE[data["done"]]
                    else:
                        from sarvam_suite import translate_task_mayura

                        try:
                            tip = translate_task_mayura(data["next"], "auto", "te-IN")
                        except Exception:
                            return self.send(
                                {"error": "Translation unavailable. Try another hint."}, status=502
                            )
                else:
                    tip = study.TIPS[action]
                return self.send({"tip": tip})
            else:
                return self.send({}, status=404)
            self.state()
        except study.Stale as exc:
            self.send({"error": str(exc)}, status=409)
        except (TypeError, ValueError):
            self.send({"error": "Check your input and try again."}, status=400)


class DashboardServer(ThreadingHTTPServer):
    # Multiple dashboard tabs can post at once while the browser refreshes state.
    request_queue_size = 32


def serve(uid, demo=False):
    db.init_db()
    server = DashboardServer(("127.0.0.1", 0), Handler)
    server.host = f"127.0.0.1:{server.server_port}"
    server.prefix = "/" + secrets.token_urlsafe(24) + "/"
    server.url = "http://" + server.host + server.prefix
    server.voice_lock = threading.Lock()
    server.uid = uid
    server.demo = demo
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    db.DB_PATH = str(Path(__file__).with_name("sample.db"))
    if not study.current(1):
        sample(1)
    server = serve(1, demo=True)
    print("Sample dashboard · Ctrl+C to stop", server.url, flush=True)
    webbrowser.open(server.url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
        server.server_close()
