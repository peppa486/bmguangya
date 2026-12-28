"""Stand-ins for Bangumi, Mikan, GuangYa, AList and Jellyfin on one local port.

Used by test_webui.py, and by hand to try the web UI without any account:

    python tests/fake_services.py            # prints the address and writes work/demo/config.json
    python bmguangya.py --data work/demo
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
import sys
import threading
import time
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape


BANGUMI_TOKEN, ALIST_TOKEN, JELLYFIN_TOKEN = "test-bangumi", "test-alist", "test-jellyfin"


class World:
    def __init__(self, task_seconds: float = 0):
        self.lock = threading.RLock()
        self.task_seconds = task_seconds
        self.lag = 0.0          # seconds until a confirmed move or rename shows
        self.nodes: dict[str, dict] = {}
        self.tasks: list[dict] = []
        self.torrents: dict[str, list[str]] = {}
        self.calls: list[str] = []
        self.refreshes = 0
        self.access_token = "cloud-token-1"
        self.shows: dict[int, dict] = {}
        self.mikan: dict[str, dict] = {}
        self.dmhy: list[str] = []          # titles on the other release sites
        self.acgrip: list[str] = []
        self.fail: dict[str, int] = {}     # path prefix -> HTTP status
        self.drive_error = ""              # AList works, the drive behind it does not

    # --- cloud drive ------------------------------------------------------
    def add(self, parent: str, name: str, *, folder: bool, size: int = 0) -> str:
        with self.lock:
            node_id = str(1000 + len(self.nodes))
            self.nodes[node_id] = {
                "fileId": node_id, "parent": parent, "fileName": name, "resType": 2 if folder else 1,
                "fileSize": size, "utime": int(time.time()),
                "gcid": None if folder else hashlib.sha1((node_id + name).encode()).hexdigest()}
            return node_id

    def children(self, parent: str) -> list[dict]:
        self.finish_tasks()
        return [row for row in self.nodes.values() if row["parent"] == parent]

    def at(self, path: str) -> str | None:
        """Node ID of an AList path below /guangya."""
        parts = [part for part in path.split("/") if part]
        if not parts or parts[0] != "guangya":
            return None
        node = ""
        for part in parts[1:]:
            node = next((row["fileId"] for row in self.children(node) if row["fileName"] == part), None)
            if node is None:
                return None
        return node

    def later(self, node: str, **change: str) -> None:
        """Apply a move or rename, like GuangYa possibly after it was confirmed."""
        if self.lag:
            threading.Timer(self.lag, self.nodes[node].update, kwargs=change).start()
        else:
            self.nodes[node].update(change)

    def folder(self, path: str) -> str:
        node, walked = "", "/guangya"
        for part in path.strip("/").split("/"):
            walked += "/" + part
            node = self.at(walked) or self.add(node, part, folder=True)
        return node

    def files(self) -> list[str]:
        with self.lock:
            self.finish_tasks()
            result = []
            for row in self.nodes.values():
                if row["resType"] == 1:
                    parts, node = [row["fileName"]], row["parent"]
                    while node:
                        parts.append(self.nodes[node]["fileName"])
                        node = self.nodes[node]["parent"]
                    result.append("/".join(reversed(parts)))
            return sorted(result)

    def finish_tasks(self) -> None:
        with self.lock:
            for task in self.tasks:
                if task["status"] != 2 and time.time() - task["at"] >= self.task_seconds:
                    task["status"] = 2
                    names = [self.torrents[task["res"].rsplit(":", 1)[-1]][index] for index in task["indexes"] or [0]]
                    if len(names) == 1:
                        self.add(task["parentId"], task["fileName"], folder=False, size=734003200)
                        continue
                    folder = self.add(task["parentId"], task["fileName"], folder=True)
                    for name in names:
                        self.add(folder, name, folder=False, size=734003200)

    # --- content ----------------------------------------------------------
    def show(self, subject_id: int, name: str, kind: int, total: int, aired: int, *, watched: int = 0,
             mikan: str = "", mikan_name: str = "", releases: list[str] | None = None) -> None:
        self.shows[subject_id] = {"name": name, "kind": kind, "total": total, "aired": aired, "watched": watched}
        if mikan:
            self.mikan[mikan] = {"name": mikan_name or name, "releases": releases or []}


def demo(task_seconds: float = 0) -> World:
    world = World(task_seconds)
    world.show(900000001, "星轨邮局", 3, 12, 8, watched=5, mikan="3001", releases=[
        f"[LoliHouse] 星轨邮局 / Star Post - {n:02d} [WebRip 1080p HEVC-10bit AAC][简繁内封字幕]" for n in range(1, 9)]
        + [f"[ANi] 星轨邮局 - {n:02d} [1080P][Baha][WEB-DL][AAC AVC][CHT][MP4]" for n in range(1, 9)])
    world.show(900000002, "旧书店的雨季", 1, 12, 12, mikan="3002", releases=[
        "[桜都字幕组] 旧书店的雨季 [01-12 合集][1080p][简体内嵌]"])
    world.show(900000003, "海边的修理铺", 2, 12, 12, watched=12, mikan="3003")
    world.show(900000004, "夜航巴士", 3, 10, 6, watched=2, mikan="3004", mikan_name="ナイトバス・ダイアリー", releases=[
        f"[喵萌奶茶屋] ナイトバス・ダイアリー [{n:02d}][1080p][简体]" for n in range(1, 7)])
    world.show(900000005, "纸飞机研究社", 3, 12, 12, mikan="3005", releases=[
        f"[千夏字幕组] 纸飞机研究社 [{n:02d}][1080p][简体]" for n in range(1, 13)])
    world.show(900000006, "雾都侦探物语", 1, 6, 0, mikan="3006")
    for number in range(1, 6):
        world.add(world.folder("番剧/在看/星轨邮局"),
                  f"[LoliHouse] 星轨邮局 - {number:02d} [WebRip 1080p HEVC-10bit AAC].mkv", folder=False, size=734003200)
    for number in range(1, 13):
        world.add(world.folder("番剧/在看/海边的修理铺"), f"海边的修理铺 - {number:02d}.mkv", folder=False, size=524288000)
    for number in range(1, 3):
        world.add(world.folder("番剧/在看/夜航巴士"), f"夜航巴士 - {number:02d}.mp4", folder=False, size=524288000)
    world.add(world.folder("番剧/在看/纸飞机研究社"), "纸飞机研究社 - 01.mkv", folder=False, size=1)
    world.add(world.folder("番剧/想看/纸飞机研究社"), "纸飞机研究社 - 02.mkv", folder=False, size=1)
    world.folder("电影")
    return world


def make_handler(world: World) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args) -> None:
            return

        def reply(self, payload, status: int = 200, kind: str = "application/json") -> None:
            body = payload if isinstance(payload, bytes) else (
                payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self.handle_call(b"")

        def do_POST(self) -> None:  # noqa: N802
            self.handle_call(self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        def handle_call(self, raw: bytes) -> None:
            url = urlsplit(self.path)
            query = {key: values[0] for key, values in parse_qs(url.query).items()}
            with world.lock:
                world.calls.append(url.path)
                broken = next((code for prefix, code in world.fail.items() if url.path.startswith(prefix)), None)
                if broken:
                    self.reply({"error": "simulated"}, broken)
                    return
                for prefix, method in (("/v0/", self.bangumi), ("/search/", self.bangumi), ("/api/", self.alist),
                                       ("/topics/", self.dmhy), ("/files/", self.dmhy), ("/.xml", self.acgrip),
                                       ("/Home/", self.mikan),
                                       ("/RSS/", self.mikan), ("/torrent/", self.torrent), ("/System/", self.jellyfin),
                                       ("/Library/", self.jellyfin), ("/nd.", self.guangya),
                                       ("/cloudcollection/", self.guangya)):
                    if url.path.startswith(prefix):
                        method(url.path, query, raw)
                        return
                self.reply("<html></html>", 200 if url.path == "/" else 404, "text/html")

        # --- Bangumi ------------------------------------------------------
        def bangumi(self, path: str, query: dict, _raw: bytes) -> None:
            if self.headers.get("Authorization") != "Bearer " + BANGUMI_TOKEN:
                self.reply({"title": "Unauthorized"}, 401)
                return
            if path == "/v0/me":
                self.reply({"username": "tester", "nickname": "测试用户"})
                return
            offset, limit = int(query.get("offset", 0)), int(query.get("limit", 50))
            if path.startswith("/search/subject/"):
                word = unquote(path).rsplit("/", 1)[-1]
                self.reply({"results": 1, "list": [{"id": key, "name": show["name"], "name_cn": show["name"], "air_date": self.airdate(show, 1)}
                                                   for key, show in world.shows.items() if word in show["name"]]})
                return
            if path.startswith("/v0/subjects/"):
                key = int(path.rsplit("/", 1)[-1])
                show = world.shows[key]
                self.reply({"id": key, "name": show["name"], "name_cn": show["name"], "platform": "TV", "eps": show["total"],
                            "date": self.airdate(show, 1), "infobox": [{"key": "别名", "value": [{"v": row} for row in show.get("aliases", [])]}]})
                return
            if path.endswith("/collections"):
                rows = [{"subject_id": key, "type": show["kind"], "ep_status": show["watched"], "vol_status": 0,
                         "updated_at": "2026-12-01T00:00:00+08:00",
                         "subject": {"id": key, "name": show["name"], "name_cn": show["name"], "type": 2,
                                     "platform": "TV", "eps": show["total"], "date": self.airdate(show, 1)}}
                        for key, show in world.shows.items() if show["kind"] == int(query["type"])]
            else:
                show = world.shows[int(query["subject_id"])]
                rows = [{"id": int(query["subject_id"]) * 100 + n, "subject_id": int(query["subject_id"]), "type": 0,
                         "ep": n, "sort": n, "name": f"Episode {n}", "name_cn": f"第{n}话的标题",
                         "airdate": self.airdate(show, n)} for n in range(1, show["total"] + 1)]
            self.reply({"data": rows[offset:offset + limit], "total": len(rows), "limit": limit, "offset": offset})

        @staticmethod
        def airdate(show: dict, number: int) -> str:
            weeks = number - show["aired"]
            return (dt.date.today() + dt.timedelta(days=7 * weeks - 2)).isoformat()

        # --- AList --------------------------------------------------------
        def alist(self, path: str, _query: dict, raw: bytes) -> None:
            body = json.loads(raw or b"{}")
            if path == "/api/auth/login":
                self.reply({"code": 200, "message": "success", "data": {"token": ALIST_TOKEN}})
                return
            if self.headers.get("Authorization") != ALIST_TOKEN:
                self.reply({"code": 401, "message": "token is invalidated", "data": None})
                return
            data = None
            if path == "/api/admin/storage/list":
                data = {"content": [
                    {"mount_path": "/local", "driver": "Local", "addition": "{}"},
                    {"mount_path": "/guangya", "driver": "GuangYa", "addition": json.dumps(
                        {"access_token": world.access_token, "refresh_token": "r", "device_id": "device",
                         "root_path": ""})}], "total": 2}
            elif path == "/api/fs/list":
                if world.drive_error:
                    self.reply({"code": 500, "message": world.drive_error, "data": None})
                    return
                node = world.at(body["path"])
                if node is None:
                    self.reply({"code": 500, "message": "object not found", "data": None})
                    return
                rows = [{"id": row["fileId"], "name": row["fileName"], "is_dir": row["resType"] == 2, "size": row["fileSize"],
                         "modified": dt.datetime.fromtimestamp(row["utime"], dt.timezone.utc).isoformat()} for row in world.children(node)]
                start = (body.get("page", 1) - 1) * body.get("per_page", 100)
                data = {"content": rows[start:start + body.get("per_page", 100)], "total": len(rows)}
            elif path == "/api/fs/mkdir":
                world.folder(body["path"].removeprefix("/guangya"))
            elif path == "/api/fs/rename":
                world.later(world.at(body["path"]), fileName=body["name"])
            elif path == "/api/fs/move":
                target = world.at(body["dst_dir"])
                for name in body["names"]:
                    world.later(world.at(body["src_dir"] + "/" + name), parent=target)
            self.reply({"code": 200, "message": "success", "data": data})

        # --- GuangYa ------------------------------------------------------
        def guangya(self, path: str, _query: dict, raw: bytes) -> None:
            if self.headers.get("Authorization") != "Bearer " + world.access_token:
                self.reply({"code": 117, "msg": "unauthorized"}, 401)
                return
            if path.endswith("/resolve_torrent"):
                name = re.search(rb"torrent:(.+?):end", raw, re.S).group(1).decode("utf-8")
                digest = hashlib.sha1(name.encode()).hexdigest()
                info = {"infoHash": digest, "fileName": name}
                span = re.search(r"\[(\d+)-(\d+) ?合集", name)
                numbers = range(int(span[1]), int(span[2]) + 1) if span else [None]
                info["subfiles"] = [{"fileIndex": index, "fileSize": 734003200, "fileName": (
                    f"{name[:span.start()].strip()} [{number:02d}].mkv" if number else name + ".mkv")}
                    for index, number in enumerate(numbers)]
                world.torrents[digest] = [row["fileName"] for row in info["subfiles"]]
                self.reply({"code": 0, "msg": "success", "data": {"btResInfo": info}})
                return
            body = json.loads(raw)
            if path.endswith("/get_file_list"):
                rows = world.children(body["parentId"])
                start = body["page"] * body["pageSize"]
                data = {"list": [{key: value for key, value in row.items() if key != "parent"}
                                 for row in rows[start:start + body["pageSize"]]], "total": len(rows)}
            elif path.endswith("/create_dir"):
                data = {"fileId": world.add(body["parentId"], body["dirName"], folder=True)}
            elif path.endswith("/move_file"):
                for file_id in body["fileIds"]:
                    world.later(file_id, parent=body["parentId"])
                data = {}
            elif path.endswith("/rename"):
                world.later(body["fileId"], fileName=body["newName"])
                data = {}
            elif path.endswith("/create_task"):
                task = {"taskId": f"task-{len(world.tasks) + 1}", "status": 5, "fileName": body["newName"],
                        "res": body["url"], "createTime": int(time.time()), "at": time.time(),
                        "parentId": body["parentId"], "indexes": body.get("fileIndexes")}
                world.tasks.append(task)
                data = {"taskId": task["taskId"]}
            else:
                world.finish_tasks()
                data = {"list": [{key: task[key] for key in ("taskId", "status", "fileName", "res", "createTime")}
                                 for task in world.tasks], "total": len(world.tasks), "hasMore": False}
            self.reply({"code": 0, "msg": "success", "data": data})

        # --- Mikan --------------------------------------------------------
        def mikan(self, path: str, query: dict, _raw: bytes) -> None:
            if path == "/Home/Search":
                wanted = query.get("searchstr", "")
                self.reply("".join(f'<a href="/Home/Bangumi/{key}"><span>{escape(row["name"])}</span></a>'
                                   for key, row in world.mikan.items() if wanted in row["name"] or "バス" in wanted),
                           kind="text/html")
                return
            base = "http://" + self.headers["Host"]
            if path == "/RSS/Search":
                words = query.get("searchstr", "").split()
                found = [(key, index, title) for key, row in world.mikan.items()
                         for index, title in enumerate(row["releases"]) if all(word in title for word in words)]
            else:
                found = [(query["bangumiId"], index, title)
                         for index, title in enumerate(world.mikan[query["bangumiId"]]["releases"])]
            items = "".join(
                f"<item><guid>{escape(title)}</guid><title>{escape(title)}</title><link>{base}/Home/Episode/{index}</link>"
                f'<enclosure type="application/x-bittorrent" url="{base}/torrent/{key}/{index}.torrent"/></item>'
                for key, index, title in found)
            self.reply(f"<rss><channel>{items}</channel></rss>", kind="application/xml")

        # --- other release sites ------------------------------------------
        def dmhy(self, path: str, query: dict, _raw: bytes) -> None:
            digests = {hashlib.sha1(title.encode()).hexdigest(): title for title in world.dmhy}
            if path.startswith("/files/"):
                _, _, year, month, day, name = path.split("/")
                assert f"{year}-{month}-{day}" == dt.date.today().isoformat()
                self.reply(f"torrent:{digests[name.split('.')[0]]}:end".encode(), kind="application/x-bittorrent")
                return
            words = query.get("keyword", "").split()
            when = format_datetime(dt.datetime.combine(dt.date.today(), dt.time(0, 30), dt.timezone(dt.timedelta(hours=8))))
            self.reply("<rss><channel>" + "".join(
                f"<item><title><![CDATA[{title}]]></title><link>http://share.dmhy.org/{digest}</link><pubDate>{when}</pubDate>"
                f'<enclosure url="magnet:?xt=urn:btih:{base64.b32encode(bytes.fromhex(digest)).decode()}&amp;dn=" length="1"/></item>'
                for digest, title in digests.items() if all(word in title for word in words)) + "</channel></rss>", kind="application/xml")

        def acgrip(self, _path: str, query: dict, _raw: bytes) -> None:
            base = "http://" + self.headers["Host"]
            words = query.get("term", "").split()
            self.reply("<rss><channel>" + "".join(
                f"<item><title>{escape(title)}</title><link>{base}/t/{index}</link>"
                f'<enclosure url="{base}/torrent/acgrip/{index}.torrent" type="application/x-bittorrent"/></item>'
                for index, title in enumerate(world.acgrip) if all(word in title for word in words)) + "</channel></rss>", kind="application/xml")

        def torrent(self, path: str, _query: dict, _raw: bytes) -> None:
            _, _, show, index = unquote(path).split("/")
            titles = world.acgrip if show == "acgrip" else world.mikan[show]["releases"]
            title = titles[int(index.split(".")[0])]
            self.reply(f"torrent:{title}:end".encode(), kind="application/x-bittorrent")

        def jellyfin(self, path: str, _query: dict, _raw: bytes) -> None:
            # Like Jellyfin 12, which ignores X-Emby-Token.
            if self.headers.get("Authorization") != f'MediaBrowser Token="{JELLYFIN_TOKEN}"':
                self.reply({}, 401)
                return
            world.refreshes += path == "/Library/Refresh"
            self.reply({"ServerName": "测试影院", "Version": "10.10"})

    return Handler


def start(world: World, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(world))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def config_for(address: str) -> dict:
    """Only addresses; everything else is entered through the setup guide."""
    return {"app": {"configured": False}, "bangumi": {"base_url": address}, "mikan": {"base_url": address},
            "site_urls": {"dmhy": address, "dmhy_files": address + "/files", "acgrip": address},
            "guangya": {"api_base": address, "root_dir": "", "min_request_interval_seconds": 0}, "alist": {"api_base": address}}


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / "work" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    _server, where = start(demo(task_seconds=20), int(sys.argv[1]) if len(sys.argv) > 1 else 9977)
    if not (folder / "config.json").exists():
        (folder / "config.json").write_text(json.dumps(config_for(where), indent=2), encoding="utf-8")
    print(f"{where}\nBangumi 令牌 {BANGUMI_TOKEN}，AList 令牌 {ALIST_TOKEN}，Jellyfin 密钥 {JELLYFIN_TOKEN}", flush=True)
    threading.Event().wait()
