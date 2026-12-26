"""HTTP server of the web UI (standard library only)."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from . import connect
from .library import Library
from .runner import Busy, Runner
from .settings import Settings, SettingsError, read_json, write_private


STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/app.css": ("app.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml"),
         "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json")}
SESSION_SECONDS = 30 * 24 * 3600
CSP = ("default-src 'self'; img-src 'self' data: https://api.bgm.tv https://lain.bgm.tv; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1)
    return salt.hex() + ":" + digest.hex()


def check_password(password: str, stored: str) -> bool:
    try:
        salt = bytes.fromhex(stored.split(":", 1)[0])
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), stored)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


class Denied(Exception):
    pass


class App:
    """State shared by requests: settings, runner, sessions."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.runner = Runner(settings)
        self.library = Library(settings)
        # Only digests are kept, so the file is useless to someone who reads it.
        self.sessions_path = settings.data_dir / "sessions.json"
        saved = read_json(self.sessions_path, {})
        self.sessions: dict[str, float] = saved if isinstance(saved, dict) else {}
        self.failures: dict[str, list[float]] = {}
        self.lock = threading.Lock()
        # Needed only while no password exists and the visitor is not on this machine.
        self.setup_code = f"{secrets.randbelow(10 ** 8):08d}"

    @property
    def password_hash(self) -> str:
        return str(self.settings.values["app"].get("password_hash") or "")

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()

    def _save_sessions(self) -> None:
        write_private(self.sessions_path, json.dumps(self.sessions))

    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.sessions = {key: end for key, end in self.sessions.items() if end > now}
            self.sessions[self._digest(token)] = now + SESSION_SECONDS
            self._save_sessions()
        return token

    def end_session(self, token: str) -> None:
        with self.lock:
            self.sessions.pop(self._digest(token), None)
            self._save_sessions()

    def valid_session(self, token: str) -> bool:
        return bool(token) and self.sessions.get(self._digest(token), 0) > time.time()

    def login(self, secret: str, address: str) -> str:
        now = time.time()
        with self.lock:
            self.failures = {key: recent for key, rows in self.failures.items()
                             if (recent := [at for at in rows if now - at < 300])}
            if len(self.failures.get(address, [])) >= 10:
                raise SettingsError("试错次数太多，5 分钟后再试")
            # Counted before the slow check, so parallel guesses cannot slip by.
            self.failures.setdefault(address, []).append(now)
        if self.password_hash:
            ok = check_password(secret, self.password_hash)
        else:
            ok = hmac.compare_digest(secret.strip().encode(), self.setup_code.encode())
        if not ok:
            raise SettingsError("密码不对" if self.password_hash else "安装码不对，看一下启动窗口里的 8 位数字")
        with self.lock:
            self.failures.pop(address, None)
        return self.new_session()

    # --- pages ------------------------------------------------------------
    def overview(self, _query: dict) -> dict:
        shows = self.library.shows()
        download = self.runner.results.get("download") or {}
        active = [task for task in self.library.tasks() if task["status"] in (
            "submitted", "running", "submitting", "submission_unknown", "remote_finished_waiting_for_file")]
        run = self.runner.current
        return {
            "current": self._run_view(run) if run else None, "progress": self.runner.progress(),
            "next_run": self.runner.next_run(), "mode": self.settings.values["app"]["mode"],
            "last": self._run_view(self.runner.history[0]) if self.runner.history else None,
            "scanned_at": self.library.snapshot().get("generated_at"),
            "stats": {"shows": len(shows), "present": sum(row["present"] for row in shows),
                      "missing": sum(row["missing"] for row in shows if not row["ignored"]),
                      "active": len(active)},
            "quota": {"used": download.get("daily_quota_used"), "limit": download.get("daily_quota_limit")},
            "planned": (download.get("planned") or [])[:60] if download.get("preview") else [],
            "active": active[:12], "todo": len(self.library.todo(self.runner.results)),
        }

    @staticmethod
    def _run_view(run: dict) -> dict:
        view = {key: run.get(key) for key in ("id", "kind", "preview", "title", "started_at",
                                              "finished_at", "status", "message")}
        view["stages"] = [{key: row.get(key) for key in ("stage", "label", "status", "message", "started_at",
                                                         "finished_at")} for row in run["stages"]]
        view["submitted"] = [
            {"show": item.get("show"), "episodes": item.get("episode_keys"), "title": item.get("title")}
            for row in run["stages"] for item in (row.get("result") or {}).get("submitted") or []]
        return view

    def history(self, _query: dict) -> dict:
        return {"runs": [self._run_view(run) for run in self.runner.history],
                "tasks": self.library.tasks()[:200]}

    def log(self, _query: dict) -> dict:
        lines = list(self.runner.log)
        if not lines:
            try:
                lines = (self.settings.data_dir / "last-run.log").read_text(encoding="utf-8").splitlines()
            except OSError:
                pass
        return {"lines": lines}

    # --- actions ----------------------------------------------------------
    def run(self, body: dict) -> dict:
        kind = body.get("kind")
        if kind not in ("auto", "preview", "scan"):
            raise SettingsError("不认识的运行方式")
        self._require_setup()
        self.runner.start(kind)
        return {}

    def stop(self, _body: dict) -> dict:
        self.runner.stop()
        return {}

    def _require_setup(self) -> None:
        if not self.settings.values["app"]["configured"]:
            raise SettingsError("先完成初始设置")

    def download(self, subject_id: str, body: dict) -> dict:
        self._require_setup()
        _category, show = self.library.find(subject_id)
        guids = [str(guid) for guid in body.get("guids") or []][:100]
        self.runner.start("show", subject_id=subject_id, title=str(show.get("name") or ""), guids=guids,
                          search=str(body.get("search") or "").strip()[:200])
        return {}

    def match(self, subject_id: str, body: dict) -> dict:
        self.library.find(subject_id)
        values = self.settings.get()
        overrides = values["mikan"]["subject_overrides"]
        if body.get("id"):
            if not str(body["id"]).isdigit() or not str(body.get("title") or "").strip():
                raise SettingsError("选择的条目不完整")
            overrides[subject_id] = {"bangumi_id": str(body["id"]), "title": str(body["title"]).strip(),
                                     "confirmed": True}
        else:
            overrides.pop(subject_id, None)
        self.settings.save(values)
        self._forget_unresolved(subject_id)
        return {}

    def choose_folder(self, subject_id: str, body: dict) -> dict:
        """Mark one of several same-titled folders as this show's by adding its ID."""
        path = str(body.get("path") or "")
        if path not in self.library.candidates(subject_id):
            raise SettingsError("这个文件夹不在候选里，先重新扫描")
        if self.runner.current is not None:
            raise Busy("正在运行，等它结束再试")
        name = re.sub(r"\s*\[bgm-\d+\]\s*$", "", path.rsplit("/", 1)[-1], flags=re.I).rstrip()
        values = self.settings.get()
        connect.rename(values, values["alist"]["root"] + "/" + path, f"{name} [bgm-{subject_id}]")
        self.runner.start("scan")
        return {}

    def ignore(self, subject_id: str, body: dict) -> dict:
        values = self.settings.get()
        ignored = [row for row in values["ignored_subject_ids"] if row != subject_id]
        if body.get("ignored"):
            ignored.append(subject_id)
        values["ignored_subject_ids"] = ignored
        self.settings.save(values)
        return {}

    def _forget_unresolved(self, subject_id: str) -> None:
        """A settled match leaves the to-do list now, not after the next run."""
        result = self.runner.results.get("download")
        if result:
            result["unresolved"] = [row for row in result.get("unresolved") or []
                                    if str(row.get("subject_id")) != subject_id]

    def save_settings(self, body: dict) -> dict:
        values = self.settings.merged(body)
        if values["bangumi"]["access_token"] != self.settings.values["bangumi"]["access_token"]:
            values["bangumi"]["username"] = connect.bangumi(values)["username"]
        self.settings.save(values)
        return self.settings.public()

    def finish_setup(self, body: dict) -> dict:
        values = self.settings.merged(body)
        if not values["bangumi"]["username"]:
            values["bangumi"]["username"] = connect.bangumi(values)["username"]
        if not values["download_collection_types"]:
            raise SettingsError("下载范围至少选一项")
        alist = values["alist"]
        if not values["guangya"]["root_dir"]:
            raise SettingsError("先选番剧文件夹")
        existing = connect.folders(values, alist["guangya_mount_path"])["folders"]
        if values["guangya"]["root_dir"] not in existing:
            connect.make_folder(values, alist["root"])
        values["app"]["configured"] = True
        self.settings.save(values)
        return self.settings.public()

    def test(self, name: str, body: dict) -> dict:
        if name not in connect.CHECKS:
            raise SettingsError("不认识的检查")
        return connect.CHECKS[name](self.settings.merged(body))

    def alist_folders(self, body: dict) -> dict:
        return connect.folders(self.settings.merged(body.get("settings") or {}), str(body.get("path") or "/"))

    def set_password(self, body: dict) -> dict:
        password = str(body.get("password") or "")
        if len(password) < 8:
            raise SettingsError("密码至少 8 位")
        values = self.settings.get()
        values["app"]["password_hash"] = hash_password(password)
        self.settings.save(values)
        with self.lock:
            self.sessions.clear()
        return {"_session": self.new_session()}


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    pages: dict[str, Callable[[dict], Any]] = {
        "overview": app.overview, "history": app.history, "log": app.log,
        "library": lambda _q: {"shows": app.library.shows(),
                               "scanned_at": app.library.snapshot().get("generated_at")},
        "todo": lambda _q: {"items": app.library.todo(app.runner.results)},
        "settings": lambda _q: app.settings.public(),
        "mikan": lambda q: {"results": app.library.search_mikan((q.get("q") or [""])[0])},
    }
    actions: dict[str, Callable[[dict], Any]] = {
        "run": app.run, "stop": app.stop, "settings": app.save_settings, "setup": app.finish_setup,
        "folders": app.alist_folders, "password": app.set_password,
    }
    show_actions = {"download": app.download, "match": app.match, "ignore": app.ignore,
                    "folder": app.choose_folder}

    class Handler(BaseHTTPRequestHandler):
        server_version = "bmguangya"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def _reply(self, status: int, body: bytes, kind: str, cookie: Optional[str] = None) -> None:
            self.send_response(status)
            for key, value in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))),
                               ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                               ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", CSP)):
                self.send_header(key, value)
            if cookie is not None:
                age = SESSION_SECONDS if cookie else 0
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                self.send_header("Set-Cookie", f"bmg={cookie}; Path=/; HttpOnly; SameSite=Strict"
                                               f"; Max-Age={age}{secure}")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def _json(self, status: int, payload: Any, cookie: Optional[str] = None) -> None:
            self._reply(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json", cookie)

        def _token(self) -> str:
            try:
                morsel = SimpleCookie(self.headers.get("Cookie") or "").get("bmg")
            except Exception:
                return ""
            return morsel.value if morsel else ""

        def _local(self) -> bool:
            """This machine, asking for this machine (a rebound DNS name is not)."""
            host = urlsplit("//" + (self.headers.get("Host") or "")).hostname or ""
            forwarded = self.headers.get("X-Forwarded-For") or self.headers.get("Forwarded")
            return is_loopback(self.client_address[0]) and is_loopback(host) and not forwarded

        def _allowed(self) -> bool:
            return app.valid_session(self._token()) or (not app.password_hash and self._local())

        def _dispatch(self, work: Callable[[], Any]) -> None:
            try:
                payload = work()
                cookie = payload.pop("_session", None) if isinstance(payload, dict) else None
                self._json(200, payload, cookie)
            except Denied:
                self._json(401, {"error": "请先登录"})
            except Busy as exc:
                self._json(409, {"error": str(exc)})
            except SettingsError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:
                traceback.print_exc()
                self._json(500, {"error": "程序出错了：" + type(exc).__name__})

        def do_GET(self) -> None:  # noqa: N802
            url = urlsplit(self.path)
            if url.path in FILES:
                name, kind = FILES[url.path]
                self._reply(200, (STATIC / name).read_bytes(), kind)
                return
            if not url.path.startswith("/api/"):
                self._json(404, {"error": "没有这个页面"})
                return
            self._dispatch(lambda: self._get(url.path[5:], parse_qs(url.query)))

        def _get(self, path: str, query: dict) -> Any:
            if path == "session":
                allowed = self._allowed()
                return {"allowed": allowed, "has_password": bool(app.password_hash), "local": self._local(),
                        "configured": allowed and app.settings.values["app"]["configured"]}
            if not self._allowed():
                raise Denied
            parts = path.split("/")
            if parts[0] == "show" and len(parts) in (2, 3):
                subject_id = unquote(parts[1])
                if len(parts) == 2:
                    return app.library.show(subject_id)
                if parts[2] == "releases":
                    return app.library.releases(subject_id, (query.get("q") or [""])[0].strip()[:200])
            if path not in pages:
                raise SettingsError("没有这个接口")
            return pages[path](query)

        def do_POST(self) -> None:  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= 1_000_000:
                self.close_connection = True
                self._json(413, {"error": "内容太大"})
                return
            raw = self.rfile.read(length)
            # A page on another site cannot send this content type without a
            # CORS preflight, which this server never grants.
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                self._json(415, {"error": "请求格式不对"})
                return
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = None
            if not isinstance(body, dict):
                self._json(400, {"error": "请求格式不对"})
                return
            self._dispatch(lambda: self._post(urlsplit(self.path).path.removeprefix("/api/"), body))

        def _post(self, path: str, body: dict) -> Any:
            if path == "login":
                return {"_session": app.login(str(body.get("password") or ""), self.client_address[0])}
            if not self._allowed():
                raise Denied
            if path == "logout":
                app.end_session(self._token())
                return {"_session": ""}
            parts = path.split("/")
            if parts[0] == "show" and len(parts) == 3 and parts[2] in show_actions:
                return show_actions[parts[2]](unquote(parts[1]), body)
            if parts[0] == "test" and len(parts) == 2:
                return app.test(parts[1], body)
            if path not in actions:
                raise SettingsError("没有这个接口")
            return actions[path](body)

        def log_message(self, _format: str, *_args: Any) -> None:
            return

    return Handler


def serve(app: App, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True
    return server
