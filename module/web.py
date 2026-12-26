"""Local React entry point. Flask threads never own a Telegram connection."""

import asyncio
import logging
import os
import threading
from concurrent.futures import CancelledError
from socketserver import TCPServer

from flask import Flask, jsonify, request, g
from werkzeug.exceptions import HTTPException
from werkzeug.serving import ThreadedWSGIServer

import utils
from module.config_yaml import ConfigError
from module.download_stat import get_download_result, get_total_download_speed
from module.web_login import Controller, WebError
from module.web_security import Admin, fail, published_port
from utils.format import format_byte

# Do not log URLs, headers, request bodies, Werkzeug debug pages or tracebacks.
logging.getLogger("werkzeug").setLevel(logging.ERROR)


def create_web_app(controller, *, published=None, setup=None):
    app = controller.app
    admin = Admin(app, published, setup=setup)
    controller.alive = admin.alive
    server = Flask(__name__, static_folder="static/app", static_url_path="/assets")
    server.config.update(MAX_CONTENT_LENGTH=128 * 1024, DEBUG=False, TESTING=False)
    server.before_request(admin.before)
    server.after_request(admin.after)
    server.extensions["tmd_admin"] = admin

    def invoke(operation):
        owner = g.admin
        data = request.get_json(silent=True) if request.method == "POST" else {}
        task = asyncio.run_coroutine_threadsafe(
            controller.dispatch(operation, owner, data), app.loop
        )
        try:
            return task.result(timeout=20)
        except WebError as exc:
            return fail(exc.code, exc.status)
        except (TimeoutError, CancelledError):
            task.cancel()
            return fail("service_busy", 503)
        except Exception:
            return fail("operation_failed", 500)

    @server.errorhandler(Exception)
    def safe_error(error):
        return fail(
            "request_failed", error.code if isinstance(error, HTTPException) else 500
        )

    @server.get("/")
    def index():
        return server.send_static_file("index.html")

    @server.get("/api/health")
    def health():
        return jsonify(ok=True)

    @server.get("/api/session")
    def session():
        return admin.bootstrap()

    @server.post("/api/unlock")
    def unlock():
        return admin.unlock()

    @server.post("/api/setup")
    def setup_password():
        return admin.setup_password()

    @server.post("/api/logout")
    def logout():
        response = admin.logout()
        invoke("logout")
        return response

    for path, operation, method in [
        ("state", "state", "GET"),
        ("login", "login", "POST"),
        ("settings", "settings", "GET"),
        ("settings", "save", "POST"),
        ("tasks", "tasks", "GET"),
        ("tasks", "create", "POST"),
        ("tasks/control", "control", "POST"),
        ("tasks/history", "history", "POST"),
        ("tasks/topics", "topics", "POST"),
    ]:
        server.add_url_rule(
            "/api/" + path, operation, lambda op=operation: invoke(op), methods=[method]
        )

    @server.get("/get_download_status")
    def speed():
        return jsonify(
            download_speed=format_byte(get_total_download_speed()) + "/s",
            upload_speed="0.00 B/s",
        )

    @server.get("/get_app_version")
    def version():
        return utils.__version__

    server.add_url_rule("/get_download_list", view_func=get_download_list)
    return server


class _WebHTTPServer(ThreadedWSGIServer):
    def server_bind(self):
        if self.host != "0.0.0.0":
            return super().server_bind()
        # HTTPServer asks DNS for the machine name on a wildcard bind. This can
        # block startup on macOS. Werkzeug uses the bound address for WSGI.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class WebServer:
    def __init__(self, app, *, setup=None):
        self.controller = Controller(app)
        flask = create_web_app(self.controller, published=published_port(app), setup=setup)
        try:
            self.http = _WebHTTPServer(app.web_host, app.web_port, flask)
        except (OSError, SystemExit):
            raise ConfigError("Unable to bind web_host and web_port") from None
        self.thread = threading.Thread(
            name="tmd-web", daemon=True, target=self.http.serve_forever
        )
        self.thread.start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)


def init_web(app, *, setup=None):
    return WebServer(app, setup=setup) if app.enable_web else None


def get_download_list():
    """get download list"""
    if request.args.get("already_down") is None:
        return jsonify([])

    already_down = request.args.get("already_down") == "true"
    rows = []
    for chat_id, messages in get_download_result().items():
        for idx, value in messages.items():
            if already_down and not value["complete"]:
                continue

            # Unverified or failed downloads can have all the bytes or round
            # to 100%. Reserve that display value for a verified final result.
            percent = (
                100.0
                if value["complete"]
                else min(
                    99.9,
                    round(value["down_byte"] / max(1, value["total_size"]) * 100, 1),
                )
            )
            rows.append(
                {
                    "chat": str(chat_id),
                    "id": str(idx),
                    "generation": value["generation"],
                    "status": value["status"],
                    "complete": value["complete"],
                    "filename": os.path.basename(value["file_name"]),
                    "total_size": format_byte(value["total_size"]),
                    "download_progress": str(percent),
                    "download_speed": format_byte(value["download_speed"]) + "/s",
                    "save_path": value["file_name"].replace("\\", "/"),
                    "verified_bytes": value["verified_bytes"],
                    "reused_bytes": value["reused_bytes"],
                    "new_bytes": value["new_bytes"],
                }
            )
    return jsonify(rows)
