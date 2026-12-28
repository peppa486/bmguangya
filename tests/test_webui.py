"""The web UI backend, end to end against the simulated services."""
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import requests

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import fake_services as fake  # noqa: E402
from webui import connect, library as library_module, runner as runner_module  # noqa: E402
from webui.server import App, serve  # noqa: E402
from webui.settings import Settings, SettingsError  # noqa: E402

SETUP = {"bangumi": {"access_token": fake.BANGUMI_TOKEN},
         "alist": {"token": fake.ALIST_TOKEN, "root": "/guangya/番剧", "guangya_mount_path": "/guangya"},
         "download_collection_types": [3, 1]}


class WebCase(unittest.TestCase):
    def setUp(self):
        self.world = fake.demo()
        self.services, self.address = fake.start(self.world)
        self.addCleanup(self.services.server_close)
        self.addCleanup(self.services.shutdown)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        (self.data / "config.json").write_text(json.dumps(fake.config_for(self.address)), encoding="utf-8")
        self.app = App(Settings(self.data))
        self.server = serve(self.app, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.app.runner.close)
        self.http = requests.Session()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path, status=200, **kwargs):
        response = self.http.get(f"{self.url}/api/{path}", timeout=20, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def post(self, path, body=None, status=200, **kwargs):
        response = self.http.post(f"{self.url}/api/{path}", json=body or {}, timeout=20, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def finish(self, status="done"):
        deadline = time.monotonic() + 60
        while self.app.runner.current is not None:
            self.assertLess(time.monotonic(), deadline, "the run did not finish")
            time.sleep(0.05)
        run = self.app.runner.history[0]
        self.assertEqual(run["status"], status, "\n".join(self.app.runner.log))
        return run

    def run_once(self, kind, status="done"):
        self.post("run", {"kind": kind})
        return self.finish(status)


class PipelineThroughTheUiTests(WebCase):
    def test_from_setup_to_a_sorted_library(self):
        self.assertIn("error", self.post("run", {"kind": "auto"}, 400))
        mounts = self.post("test/alist", {"alist": {"token": fake.ALIST_TOKEN}})["mounts"]
        self.assertEqual([row["path"] for row in mounts if row["guangya"]], ["/guangya"])
        self.assertTrue(self.post("setup", SETUP)["app"]["configured"])

        before = self.world.files()
        run = self.run_once("preview")
        self.assertEqual([row["stage"] for row in run["stages"]], ["scan", "download", "wrappers", "organize"])
        self.assertEqual(self.world.files(), before, "a preview changed the cloud drive")
        self.assertEqual(self.world.tasks, [])
        self.assertEqual(len(self.get("overview")["planned"]), 4)
        todo = {row["subject_id"]: row["action"] for row in self.get("todo")["items"]}
        self.assertEqual(todo, {"900000004": "match", "900000005": "folder"})

        # Settle both to-do items the way the page does.
        self.post("show/900000004/match", {"id": "3004", "title": "Mikan 条目 3004"})
        self.post("show/900000005/folder", {"path": "电影"}, 400)
        self.post("show/900000005/folder", {"path": "在看/纸飞机研究社"})
        self.finish()
        self.assertEqual(self.get("todo")["items"], [])

        self.run_once("auto")
        self.assertEqual(len(self.world.tasks), 19)
        run = self.run_once("auto")
        self.assertEqual(len(self.world.tasks), 19, "an episode was downloaded twice")
        self.assertEqual(run["message"], "没有新的可下载内容")
        files = self.world.files()
        for expected in ("番剧/在看/星轨邮局/EP08.mkv", "番剧/在看/夜航巴士/EP06.mkv", "番剧/想看/旧书店的雨季/EP12.mkv",
                         "番剧/在看/纸飞机研究社 [bgm-900000005]/EP12.mkv", "番剧/看过/海边的修理铺/EP01.mkv",
                         # The folder that was not chosen stays as it was.
                         "番剧/想看/纸飞机研究社/纸飞机研究社 - 02.mkv"):
            self.assertIn(expected, files)
        self.assertEqual(sum(row["missing"] for row in self.get("library")["shows"]), 0)
        self.assertEqual({task["status"] for task in self.get("history")["tasks"]}, {"completed"})

    def test_one_chosen_release_is_downloaded_even_outside_the_preferences(self):
        self.post("setup", SETUP)
        self.run_once("scan")
        self.post("show/900000001/match", {"id": "3001", "title": "星轨邮局"})
        rows = self.get("show/900000001/releases")["releases"]
        chosen = next(row for row in rows if row["episodes"] == ["EP07"] and not row["recommended"])
        self.post("show/900000001/download", {"guids": [chosen["guid"]]})
        self.finish()
        self.assertEqual([task["res"] for task in self.world.tasks],
                         ["magnet:?xt=urn:btih:" + hashlib.sha1(chosen["title"].encode()).hexdigest()])
        used = [row["title"] for row in self.get("show/900000001/releases")["releases"] if row["used"]]
        self.assertEqual(used, [chosen["title"]])
        # A finished show waits for a full run before its folder is moved.
        self.assertIn("番剧/在看/海边的修理铺/海边的修理铺 - 01.mkv", self.world.files())
        self.run_once("auto")
        self.assertIn("番剧/看过/海边的修理铺/EP01.mkv", self.world.files())

    def test_moves_that_show_up_late_are_waited_for(self):
        self.world.lag = 0.4
        self.post("setup", SETUP)
        self.run_once("auto")
        files = self.world.files()
        self.assertIn("番剧/看过/海边的修理铺/EP12.mkv", files)
        self.assertIn("番剧/在看/星轨邮局/EP05.mkv", files)

    def test_a_show_without_a_mikan_entry_is_downloaded_from_a_search(self):
        self.world.show(900000007, "冰川电台", 3, 12, 12)
        halves = [f"【诸神字幕组】[冰川电台][{part}合集][720P][中日文字幕][MKV]" for part in ("01-06", "07-12")]
        self.world.mikan["3009"] = {"name": "剧场版 冰川电台", "releases": halves + [
            "[北宇治字幕组] 剧场版 冰川电台 [BDRip][1080P]", "[ANi] 冰川电台 - 12 [1080P][CHT]"]}
        self.post("setup", SETUP)
        self.run_once("preview")
        self.assertEqual({row["subject_id"]: row["action"] for row in self.get("todo")["items"]}["900000007"], "match")
        self.assertEqual(self.get("show/900000007/releases"), {"mikan": None, "releases": []})

        rows = {row["title"]: row for row in self.get("show/900000007/releases", params={"q": "冰川电台"})["releases"]}
        self.assertEqual([rows[title]["needed"] for title in halves], [6, 6])
        movie = rows["[北宇治字幕组] 剧场版 冰川电台 [BDRip][1080P]"]
        self.assertEqual((movie["format"], movie["needed"]), ("剧场版", 0))

        # Two halves of the season, and an episode one of them already has.
        self.post("show/900000007/download", {"search": "冰川电台", "guids": [*halves, "[ANi] 冰川电台 - 12 [1080P][CHT]"]})
        self.assertEqual(self.finish()["message"], "新提交 2 个下载")
        self.run_once("scan")
        show = self.get("show/900000007")
        self.assertEqual({row["state"] for row in show["episodes"]}, {"present"})

    def test_an_old_show_without_a_mikan_entry_is_found_on_other_sites(self):
        self.world.show(900000008, "极光旅馆 第二季", 1, 12, 12)
        season, first = "[诸神字幕组][极光旅馆 第2季][01-12 合集][简体][1080P]", "[诸神字幕组][极光旅馆][01-12 合集][简体][1080P]"
        self.world.dmhy = [first, season, "[诸神字幕组][极光旅馆 S3][01][简体]"]
        self.world.acgrip = ["[ANi] 极光旅馆 第二季 - 12 [1080P][简体]"]
        self.post("setup", SETUP)
        self.run_once("auto")
        self.assertIn("番剧/想看/极光旅馆 第二季/EP12.mkv", self.world.files())
        used = {row["title"] for row in self.get("show/900000008")["tasks"]}
        self.assertEqual(used, {season})
        searches = self.world.calls.count("/topics/rss/rss.xml")
        self.run_once("auto")
        self.assertEqual(self.world.calls.count("/topics/rss/rss.xml"), searches, "searched again within a day")

        rows = {row["title"]: row for row in self.get(
            "show/900000008/releases", params={"q": "极光旅馆 第二季"})["releases"]}
        self.assertEqual(set(rows), {*self.world.dmhy, *self.world.acgrip})
        self.assertEqual((rows[self.world.dmhy[2]]["season"], rows[self.world.dmhy[2]]["needed"]), ("other", 0))
        self.assertEqual([rows[title]["season"] for title in (season, first)], ["", "unclear"])
        self.assertEqual(rows[season]["site"], "动漫花园")

    def test_other_sites_are_left_alone_when_turned_off(self):
        self.world.dmhy = ["[诸神字幕组][夜航巴士][01-06][简体][1080P]"]
        self.post("setup", SETUP)
        self.assertFalse(self.post("settings", {"search_more_sites": False})["search_more_sites"])
        self.run_once("preview")
        self.assertNotIn("/topics/rss/rss.xml", self.world.calls)

    def test_a_pick_that_cannot_be_used_says_why(self):
        self.post("setup", SETUP)
        self.run_once("scan")
        title = "[桜都字幕组] 旧书店的雨季 [01-12 合集][1080p][简体内嵌]"
        self.post("show/900000002/download", {"search": "旧书店", "guids": [title]})
        self.finish()
        self.post("show/900000002/download", {"search": "旧书店", "guids": [title]})
        self.assertEqual(self.finish()["message"], "没有下载：选的集已经有了，或正在下载")

    def test_ignored_show_is_left_out(self):
        self.post("setup", SETUP)
        self.post("show/900000001/ignore", {"ignored": True})
        self.run_once("preview")
        self.assertEqual({row["show"] for row in self.get("overview")["planned"]}, {"旧书店的雨季"})
        self.assertNotIn("900000001", {row["subject_id"] for row in self.get("todo")["items"]})

    def test_jellyfin_gets_an_index_and_one_refresh(self):
        self.post("setup", SETUP)
        media = self.data / "media"
        incomplete = {"app": {"jellyfin": True}, "jellyfin": {"base_url": self.address, "token": fake.JELLYFIN_TOKEN}}
        self.assertIn("媒体库目录", self.post("settings", incomplete, 400)["error"])
        self.post("settings", {**incomplete, "media_root": str(media), "app": {"jellyfin": True, "organize": False},
                               "alist": {"public_url": "http://nas.test:5244", "username": "viewer", "password": "pw"}})
        self.run_once("auto")
        self.assertEqual(self.world.refreshes, 1)
        # 21 files at first and 15 new ones, without the two in same-titled folders.
        self.assertEqual(len(list(media.rglob("*.strm"))), 34)
        self.run_once("auto")
        self.assertEqual(self.world.refreshes, 1, "nothing changed, so Jellyfin must not rescan")

    def test_an_outage_is_explained_and_the_next_run_recovers(self):
        self.post("setup", SETUP)
        self.world.fail["/nd."] = 503
        run = self.run_once("auto", "failed")
        self.assertEqual([row["stage"] for row in run["stages"]], ["scan"])
        self.assertEqual(run["message"], "AList 或光鸭暂时连不上")
        self.world.fail["/nd."] = 401
        self.assertEqual(self.run_once("auto", "failed")["message"], connect.GUANGYA_LOGIN)
        self.world.fail.clear()
        self.world.fail["/RSS/"] = 502
        self.run_once("preview")
        self.assertIn("Mikan 暂时连不上", {row["title"] for row in self.get("todo")["items"]})
        self.world.fail.clear()
        self.run_once("preview")
        self.assertEqual(len(self.get("overview")["planned"]), 4)

    def test_stop_ends_the_run(self):
        self.post("setup", SETUP)
        self.post("run", {"kind": "auto"})
        self.assertIn("error", self.post("run", {"kind": "auto"}, 409))
        self.post("stop")
        self.assertEqual(self.finish("stopped")["message"], "已手动停止")


class DriveErrorTests(WebCase):
    def test_what_alist_passes_on_is_explained(self):
        body = {"settings": {"alist": {"token": fake.ALIST_TOKEN}}, "path": "/guangya"}
        for raw, words in (
                ('failed get objs: failed get dir: failed get root obj: refresh token failed: '
                 '{"error":"invalid_grant","error_code":4126,"', "光鸭登录已失效"),
                ("failed get objs: object not found", "找不到这个文件夹"),
                ("failed get storage: storage not found; please add a storage first", "找不到光鸭存储"),
                ("Post https://x.test: context deadline exceeded", "AList 连不上光鸭"),
                ("something new token=abc123", "原因：something new token=***")):
            self.world.drive_error = raw
            with self.subTest(raw=raw):
                self.assertIn(words, self.post("folders", body, 400)["error"])
        summary = {"errors": [{"stage": "list", "code": "alist_business_error",
                               "message": "AList list business code was not 200: 500 refresh token failed"}]}
        self.assertEqual(runner_module.explain_failure("organize", summary), connect.GUANGYA_LOGIN)

    def test_a_bangumi_outage_while_downloading_is_not_blamed_on_alist(self):
        for status, words in ((None, "Bangumi 暂时连不上"), (401, "Bangumi 令牌失效")):
            issue = library_module.downloads.BangumiUnavailable(status)
            self.assertIn(words, runner_module.explain_failure("download", {
                "status": "error", "error_type": "BangumiUnavailable", "message": str(issue), "errors": [issue.issue]}))
        self.assertIn("上次读到的收藏", runner_module.describe(
            "download", {"submitted_count": 2, "collections_read_at": "2026-01-01T00:00:00+00:00"}, False))

    def test_a_refused_jellyfin_refresh_is_not_blamed_on_alist(self):
        text = runner_module.explain_failure("jellyfin", {
            "status": "error", "error": "Jellyfin library refresh POST returned HTTP 401"})
        self.assertIn("Jellyfin", text)
        self.assertNotIn("AList", text)


class AccessTests(WebCase):
    REMOTE = {"Host": "bmg.example.com"}

    def test_other_devices_need_the_setup_code_then_the_password(self):
        self.assertFalse(self.get("session", headers=self.REMOTE)["allowed"])
        for path in ("overview", "library", "todo", "history", "log", "settings", "show/1", "mikan?q=a"):
            self.get(path, 401, headers=self.REMOTE)
        for path in ("run", "stop", "settings", "setup", "password", "folders", "test/alist", "show/1/download",
                     "show/1/match", "show/1/ignore", "show/1/folder", "logout"):
            self.post(path, {}, 401, headers=self.REMOTE)
        self.post("login", {"password": "00000000x"}, 400, headers=self.REMOTE)
        self.post("login", {"password": self.app.setup_code}, headers=self.REMOTE)
        self.assertTrue(self.get("session", headers=self.REMOTE)["allowed"])
        self.post("password", {"password": "short"}, 400)
        self.post("password", {"password": "a-long-password"})
        self.assertTrue(self.get("session")["allowed"], "setting a password must not sign this device out")

        other = requests.Session()
        self.assertEqual(other.get(self.url + "/api/overview", timeout=5).status_code, 401)
        for secret, status in ((self.app.setup_code, 400), ("a-long-password", 200)):
            answer = other.post(self.url + "/api/login", json={"password": secret}, timeout=5)
            self.assertEqual(answer.status_code, status)
        self.assertIn("HttpOnly", answer.headers["Set-Cookie"])
        # A restart keeps people signed in; signing out does not.
        self.assertTrue(App(Settings(self.data)).valid_session(other.cookies["bmg"]))
        token = other.cookies["bmg"]
        other.post(self.url + "/api/logout", json={}, timeout=5)
        self.assertFalse(self.app.valid_session(token))
        saved = "".join(path.read_text(encoding="utf-8") for path in self.data.glob("*.json"))
        self.assertNotIn("a-long-password", saved)
        self.assertNotIn(token, saved)

    def test_a_proxy_on_this_machine_does_not_count_as_local(self):
        self.assertFalse(self.get("session", headers={"X-Forwarded-For": "203.0.113.7"})["allowed"])

    def test_password_guessing_is_slowed_down(self):
        for _ in range(10):
            self.post("login", {"password": "wrong"}, 400, headers=self.REMOTE)
        self.assertIn("5 分钟", self.post("login", {"password": self.app.setup_code}, 400, headers=self.REMOTE)["error"])

    def test_forms_from_other_sites_are_refused(self):
        response = self.http.post(self.url + "/api/run", data='{"kind": "auto"}', timeout=5,
                                  headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 415)

    def test_only_listed_files_are_served(self):
        self.assertEqual(self.http.get(self.url + "/", timeout=5).status_code, 200)
        for path in ("/../settings.py", "/%2e%2e/settings.py", "/config.json", "/static/app.js"):
            self.assertEqual(self.http.get(self.url + path, timeout=5).status_code, 404, path)

    def test_secrets_never_reach_the_page(self):
        self.post("setup", SETUP)
        self.run_once("preview")
        pages = json.dumps([self.get(path) for path in ("settings", "overview", "history", "log", "todo", "library")])
        for secret in (fake.BANGUMI_TOKEN, fake.ALIST_TOKEN, self.world.access_token):
            self.assertNotIn(secret, pages)
        self.assertEqual(self.get("settings")["alist"]["token"], {"set": True})
        self.assertFalse((self.data / "run-config.json").exists())
        if os.name != "nt":
            self.assertEqual((self.data / "config.json").stat().st_mode & 0o777, 0o600)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)

    def test_bad_values_are_refused_with_a_readable_reason(self):
        settings = Settings(self.data)
        for patch, words in (
                ({"app": {"mode": "x"}}, "预览或自动"), ({"app": {"interval_minutes": 5}}, "15 分钟"),
                ({"app": {"password_hash": "x"}}, "不认识"), ({"state_path": "/etc/passwd"}, "不认识"),
                ({"bangumi": {"base_url": "http://evil.test"}}, "不认识"), ({"media_root": "media"}, "完整路径"),
                ({"alist": {"api_base": "http://a:b@host"}}, "用户名和密码"),
                ({"alist": {"root": "/other/番剧", "guangya_mount_path": "/guangya"}}, "光鸭挂载目录")):
            with self.subTest(patch=patch), self.assertRaisesRegex(SettingsError, words):
                settings.merged(patch)

    def test_an_empty_secret_keeps_the_saved_one(self):
        settings = Settings(self.data)
        settings.save(settings.merged({"alist": {"token": "one", "api_base": "nas:5244/"}}))
        values = settings.merged({"alist": {"token": ""}})
        self.assertEqual((values["alist"]["token"], values["alist"]["api_base"]), ("one", "http://nas:5244"))

    def test_config_of_the_systemd_version_is_taken_over(self):
        example = json.loads((HERE.parent / "config" / "runtime.example.json").read_text(encoding="utf-8"))
        example["bangumi"]["access_token"] = "token"
        path = self.data / "old.json"
        path.write_text(json.dumps(example), encoding="utf-8")
        settings = Settings(self.data / "new", path)
        self.assertTrue(settings.values["app"]["configured"])
        self.assertEqual(settings.values["app"]["mode"], "preview")
        self.assertEqual(settings.values["state_path"], example["state_path"])


class RunnerTests(unittest.TestCase):
    def test_schedule_waits_for_the_first_manual_run_and_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(Path(folder))
            settings.values["app"].update(configured=True, interval_minutes=30)
            runner = runner_module.Runner(settings)
            with mock.patch.object(runner, "start") as start, \
                    mock.patch.object(runner.closed, "wait", side_effect=[False, True]):
                runner.schedule_forever()
                start.assert_not_called()
            runner.last_finished = "2026-01-01T00:00:00+00:00"
            runner._save()
            again = runner_module.Runner(settings)
            with mock.patch.object(again, "start") as start, \
                    mock.patch.object(again.closed, "wait", side_effect=[False, True]):
                again.schedule_forever()
                start.assert_called_once_with("scheduled")

    def test_log_lines_are_redacted(self):
        text = runner_module.redact(
            'Authorization: Bearer abc.def access_token="xyz" http://user:pass@host/ token=qq')
        for secret in ("abc.def", "xyz", "pass", "qq"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
