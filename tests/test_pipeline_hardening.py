"""Regression tests for failures that used to stall or corrupt the pipeline."""
import copy
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import zoneinfo
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "scripts")))

import cloud_api  # noqa: E402
import test_bangumi_cloud_download as dl_base  # noqa: E402
import test_library_inventory as inv_base  # noqa: E402
import test_reconcile_cloud_library as rec_base  # noqa: E402
import test_sync_library_strm as strm_base  # noqa: E402

dl = dl_base.mod
inv = inv_base.inv
rec = rec_base.rec
sync = strm_base.sync


def iso(**ago):
    return (datetime.now(timezone.utc) - timedelta(**ago)).isoformat(timespec="seconds")


def rss(number, *, title=None, guid=None):
    return {
        "guid": guid or f"guid-{number}",
        "title": title or f"[Group] 测试番 [{number:02d}] [简中][1080p]",
        "torrent_url": f"https://example.com/{guid or number}.torrent",
    }


class DownloaderFixture(unittest.TestCase):
    """Run process_collections against the fakes of the existing batch tests."""

    def build(self, *, dry_run=False, missing=(1, 2), items=None, state=None, **kwargs):
        helper = dl_base.BangumiCloudDownloadBatchIntegrationTests()
        if kwargs.get("single_video"):
            # An explicit file list makes the fake return a new hash per torrent.
            kwargs.setdefault("single_video_subfiles", [{"fileIndex": 0, "fileName": "Movie.mkv"}])
        fixture = helper._fixture(
            dry_run=dry_run, missing_numbers=missing,
            rss_items=items if items is not None else [rss(1), rss(2)], **kwargs)
        self.addCleanup(helper._restore, fixture)
        self.cfg, self.client, self.state_path, self.inventory_path = fixture[:4]
        self.cfg["max_batch_episode_span"] = 0
        if state is not None:
            Path(self.state_path).write_text(json.dumps(state), encoding="utf-8")
        return fixture

    def run_sync(self, *, dry_run=False):
        return dl.process_collections(self.cfg, self.client, dry_run=dry_run)

    def saved_state(self):
        return json.loads(Path(self.state_path).read_text(encoding="utf-8"))

    def edit_inventory(self, edit):
        path = Path(self.inventory_path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        edit(payload)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class DeletedDownloadTests(unittest.TestCase):
    def test_a_deleted_download_blocks_only_automatic_runs(self):
        digest = "a" * 40
        task = {"taskId": "9", "status": 2, "res": "magnet:?xt=urn:btih:" + digest, "fileDeleted": True}
        self.assertTrue(dl.has_active_hash_task({}, [task], digest))
        self.assertFalse(dl.has_active_hash_task({}, [task], digest, again_if_deleted=True))
        for other in ({**task, "fileDeleted": False}, {**task, "status": 5}):
            self.assertTrue(dl.has_active_hash_task({}, [other], digest, again_if_deleted=True))


class SettleTests(unittest.TestCase):
    def test_a_late_result_is_looked_for_again(self):
        seen = iter(["source", "source", "target", "never"])
        with mock.patch.object(dl.settle, "WAITS", (1, 2, 4)), mock.patch.object(dl.settle.time, "sleep") as sleep:
            self.assertEqual(dl.settle.until_settled(lambda: next(seen), lambda value: value == "target"), "target")
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
            self.assertEqual(dl.settle.until_settled(lambda: "source", lambda value: value == "target"), "source")

    def test_the_day_in_china_needs_no_time_zone_database(self):
        """Python on Windows has none unless tzdata is installed."""
        self.addCleanup(zoneinfo.reset_tzpath)
        zoneinfo.reset_tzpath(to=[])
        zoneinfo.ZoneInfo.clear_cache()
        with mock.patch.dict(sys.modules, {"tzdata": None}):
            with self.assertRaises(zoneinfo.ZoneInfoNotFoundError):
                zoneinfo.ZoneInfo("Asia/Shanghai")
            self.assertTrue(dl.task_created_today({"createTime": "2026-01-01T17:00:00+00:00"},
                                                  datetime(2026, 1, 2).date()))


class TooFrequentTests(unittest.TestCase):
    """GuangYa's code 127, seen on a real library scanned at 50 requests a second."""

    def client(self, codes, **config):
        answers = iter(codes)
        self.sent = []

        def request(method, url, **_kwargs):
            self.sent.append(url)
            code = next(answers)
            body = {"code": code, "msg": "操作过于频繁，请稍后重试"} if code else {
                "msg": "success", "data": {"total": 0, "list": [], "taskId": "t"}}
            return mock.Mock(status_code=200, json=lambda: body, raise_for_status=lambda: None)

        provider = mock.Mock(get=lambda **_k: {"access_token": "a", "device_id": "d"})
        return cloud_api.GuangYaClient(config, session=mock.Mock(request=request), credential_provider=provider)

    def test_reads_and_writes_wait_and_are_sent_again(self):
        for call in (lambda c: c.get_file_list("x"), lambda c: c.create_task({"url": "u"})):
            client = self.client([127, 127, None])
            with mock.patch.object(cloud_api.time, "sleep") as sleep:
                call(client)
            self.assertEqual(len(self.sent), 3)
            self.assertIn(mock.call(1.5), sleep.call_args_list)

    def test_it_gives_up_with_the_code_when_refused_for_long(self):
        client = self.client([127] * 9)
        with mock.patch.object(cloud_api.time, "sleep"), self.assertRaises(cloud_api.GuangYaAPIError) as caught:
            client.create_task({"url": "u"})
        self.assertEqual((caught.exception.code, len(self.sent)), (127, 5))

    def test_requests_are_spaced_out_across_clients(self):
        cloud_api._NEXT_REQUEST.clear()
        first, second = self.client([None] * 9), self.client([None] * 9)
        with mock.patch.object(cloud_api.time, "sleep") as sleep:
            for client in (first, second, first):
                client.get_file_list("x")
        waits = [call.args[0] for call in sleep.call_args_list]
        self.assertEqual(len(waits), 2)
        self.assertAlmostEqual(waits[1], 0.2, delta=0.06)


class BatchTitleTests(unittest.TestCase):
    def test_ranges_are_read_in_the_ways_release_groups_write_them(self):
        for part, expected in (
                ("[01-12 合集]", (1, 12)), ("[01-12合集]", (1, 12)), ("第01-12话", (1, 12)), ("[01v2-12]", (1, 12)),
                ("S01E01-E12", (1, 12)), ("[01-12Fin]", (1, 12)), ("- 05 [HEVC-10bit]", (5, 5)),
                ("[05][2026-01-02]", (5, 5)), ("S01E05", (5, 5))):
            title = f"[Group] 测试番 {part} [1080p]"
            with self.subTest(title=title):
                self.assertEqual(dl.extract_episode_span(title), expected)
                self.assertEqual(dl.is_single_episode_candidate(title), expected[0] == expected[1])


class DownloaderResilienceTests(DownloaderFixture):
    def test_old_snapshot_is_refused_even_when_its_stored_age_is_zero(self):
        # The inventory writes age_seconds once, at scan time, so it is always 0.
        self.build()
        self.edit_inventory(lambda payload: payload.update(generated_at=iso(days=3)))
        with self.assertRaisesRegex(RuntimeError, "stale"):
            self.run_sync()

    def test_one_broken_torrent_does_not_stop_the_other_episodes(self):
        self.build(single_video=True)
        original = self.client.resolve_torrent

        def resolve(url):
            if url.endswith("/1.torrent"):
                raise cloud_api.GuangYaAPIError("Unable to resolve torrent safely")
            return original(url)

        self.client.resolve_torrent = resolve
        summary = self.run_sync()
        self.assertEqual([row["episode_key"] for row in summary["submitted"]], ["EP02"])
        self.assertIn("torrent_resolve_failed", {row["reason"] for row in summary["skipped"]})

    def test_broken_source_lets_the_next_run_use_another_release(self):
        better = rss(1, guid="better", title="[Group] 测试番 [01] [简中][1080p][HEVC]")
        other = rss(1, guid="other")
        self.build(missing=(1,), items=[better, other], single_video=True)
        original = self.client.resolve_torrent

        def resolve(url):
            if "better" in url:
                raise cloud_api.GuangYaAPIError("Unable to resolve torrent safely")
            return original(url)

        self.client.resolve_torrent = resolve
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertEqual(self.run_sync()["submitted_count"], 1)
        self.assertEqual(self.saved_state()["cloud_tasks"]["other"]["status"], "submitted")

    def test_mikan_outage_for_a_show_is_reported_not_fatal(self):
        self.build()
        dl.MikanClient.fetch_rss_items = lambda _self, _id: (_ for _ in ()).throw(
            urllib.error.URLError("offline"))
        summary = self.run_sync()
        self.assertEqual(summary["unresolved"][0]["reason"], "mikan_request_failed")

    def test_airing_limit_applies_to_missing_episodes_not_to_the_whole_feed(self):
        self.build(dry_run=True, missing=(3, 4), items=[rss(n) for n in range(1, 6)])
        self.cfg["limit_airing_subjects_to_latest"] = True
        with mock.patch.object(dl, "is_subject_airing", return_value=True):
            summary = self.run_sync(dry_run=True)
        self.assertEqual([row["episode_key"] for row in summary["planned"]], ["EP04"])

    def test_blocked_folder_move_only_skips_its_own_show(self):
        fixture = self.build(single_video=True)
        dl.plan_subject_sync_actions = lambda *a, **k: [{
            "action": "move", "subject_id": "99", "folder_id": "folder-99", "title": "别的番",
            "from_category": "想看", "to_category": "在看", "show_dir": "别的番"}]
        dl.apply_subject_sync_actions = fixture[7]
        original = self.client.get_file_list

        def listing(parent_id, page_size, page):
            rows = {
                "": [("root", "Anime")], "root": [("wish", "想看"), ("watching", "在看")],
                "wish": [("folder-99", "别的番")], "watching": [("someone-else", "别的番")],
            }.get(parent_id)
            if rows is None:
                return original(parent_id, page_size, page)
            items = [{"fileId": i, "fileName": n, "resType": 2} for i, n in rows]
            return {"data": {"list": items, "total": len(items)}}

        self.client.get_file_list = listing
        summary = self.run_sync()
        self.assertEqual(summary["submitted_count"], 2)
        self.assertEqual(summary["blocked_sync_actions"][0]["subject_id"], "99")


class BangumiOutageTests(DownloaderFixture):
    """The download step reads Bangumi itself, minutes after the scan did."""

    def outage(self, error=None, *, keep=lambda saved: None, **kwargs):
        self.build(single_video=True, **kwargs)
        self.cfg["bangumi"] = {**self.cfg.get("bangumi", {}), "username": "u"}
        cache = {}
        inv._remember_collections(cache, "u", dl.BangumiClient({}).get_combined_anime_collections([3]), iso(hours=1))
        keep(cache["collections"])
        path = Path(self.state_path + ".cache.json")
        path.write_text(json.dumps(cache), encoding="utf-8")
        self.addCleanup(path.unlink)
        self.cfg["cache"] = {"path": str(path)}

        def down(_client, _types):
            raise error or TimeoutError("The read operation timed out")
        patch = mock.patch.object(dl.BangumiClient, "get_combined_anime_collections", down)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def http(status):
        return urllib.error.HTTPError("https://example.com", status, "x", {}, None)

    def test_downloads_go_on_with_the_collections_of_the_last_scan(self):
        for error in (None, self.http(503), urllib.error.URLError("down"), ConnectionResetError()):
            self.outage(error)
            summary = self.run_sync()
            self.assertEqual(summary["submitted_count"], 2)
            self.assertTrue(summary["collections_read_at"])

    def test_old_foreign_or_incomplete_collections_are_not_used(self):
        for keep in (lambda saved: saved.update(fetched_at=iso(hours=25)), lambda saved: saved.update(username="x"),
                     lambda saved: saved["data"][0].pop("ep_status")):
            self.outage(keep=keep)
            with self.assertRaises(dl.BangumiUnavailable):
                self.run_sync()

    def test_a_refused_token_is_not_hidden(self):
        self.outage(self.http(401))
        with self.assertRaises(dl.BangumiUnavailable) as caught:
            self.run_sync()
        self.assertEqual(caught.exception.issue["http_status"], 401)

    def test_no_folder_is_moved_by_a_list_that_may_be_out_of_date(self):
        self.outage()
        moves = []
        with mock.patch.object(dl, "plan_subject_sync_actions", lambda *a, **k: [{"subject_id": "1", "action": "move"}]), \
                mock.patch.object(dl, "apply_subject_sync_actions", lambda _c, _r, actions, *a, **k: moves.extend(actions) or []):
            self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertEqual(moves, [])


class DownloaderTaskLifecycleTests(DownloaderFixture):
    def task(self, **extra):
        return {"subject_id": "1", "episode_key": "EP01", "episode_keys": ["EP01"],
                "target_name": "EP01.mkv", "info_hash": "c" * 40, "task_id": "old-task",
                "status": "submitted", "quota_reserved": True, "submitted_at": iso(days=5), **extra}

    def test_old_reservations_do_not_use_up_todays_quota(self):
        tasks = {f"old-{i}": self.task(subject_id="77", task_id=None, status="submission_unknown",
                                       info_hash=f"{i:040x}") for i in range(5)}
        self.build(state={"cloud_tasks": tasks}, single_video=True)
        self.cfg["daily_cloud_task_quota"] = 5
        self.assertEqual(self.run_sync()["submitted_count"], 2)

    def test_finished_task_without_a_file_does_not_block_the_episode_forever(self):
        self.build(missing=(1,), items=[rss(1)], state={"cloud_tasks": {"dead": self.task()}},
                   single_video=True)
        self.client.list_all_tasks = lambda: [{
            "taskId": "old-task", "status": 2, "res": "magnet:?xt=urn:btih:" + "c" * 40,
            "createTime": (datetime.now(timezone.utc) - timedelta(days=5)).timestamp()}]
        self.assertEqual(self.run_sync()["submitted_count"], 1)
        self.assertEqual(self.saved_state()["cloud_tasks"]["dead"]["status"], "file_missing")

    def open_task(self, hours, *, items, remote_status=1, **state):
        """EP01 was submitted that long ago and GuangYa still lists it as open."""
        self.build(missing=(1,), items=items, single_video=True, state={
            "cloud_tasks": {"slow": self.task(submitted_at=iso(hours=hours))}, **state})
        self.remote = {"taskId": "old-task", "status": remote_status, "res": "magnet:?xt=urn:btih:" + "c" * 40,
                       "createTime": (datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp()}
        self.client.list_all_tasks = lambda: [self.remote]

    def test_a_download_open_for_a_day_gives_another_release_its_turn_once(self):
        for remote_status in (1, 5):
            self.open_task(25, items=[rss(1, guid="slow"), rss(1, guid="other")], remote_status=remote_status)
            self.assertEqual([row["episode_key"] for row in self.run_sync()["submitted"]], ["EP01"])
            tasks = self.saved_state()["cloud_tasks"]
            self.assertEqual((tasks["slow"]["status"], tasks["other"]["status"]), ("stalled", "submitted"))
            self.assertEqual(self.run_sync()["submitted_count"], 0)

    def test_a_download_open_for_less_than_a_day_is_waited_for(self):
        self.open_task(23, items=[rss(1, guid="slow"), rss(1, guid="other")])
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertEqual(self.saved_state()["cloud_tasks"]["slow"]["status"], "submitted")

    def test_a_stalled_torrent_is_not_submitted_again_and_lets_later_ones_through(self):
        self.open_task(25, items=[rss(1, guid="slow"), rss(1, guid="same-torrent")])
        resolve = self.client.resolve_torrent
        self.client.resolve_torrent = lambda url: {"data": {"btResInfo": {
            "infoHash": "c" * 40, "subfiles": [{"fileIndex": 0, "fileName": "a.mkv"}]}}}
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertIn("same-torrent", self.saved_state()["unusable_sources"])
        self.client.resolve_torrent = resolve
        self.assertEqual(self.run_sync()["submitted_count"], 0)

    def test_a_stalled_download_that_finishes_or_fails_later_is_followed(self):
        for remote_status, expected in ((2, "remote_finished_waiting_for_file"), (3, "failed")):
            self.open_task(25, items=[rss(1, guid="slow")])
            self.run_sync()
            self.remote["status"] = remote_status
            self.run_sync()
            self.assertEqual(self.saved_state()["cloud_tasks"]["slow"]["status"], expected)

    def test_another_group_steps_in_only_where_the_usual_one_failed(self):
        def release(group, number):
            return rss(number, guid=f"{group}-{number}", title=f"[{group}] 测试番 [{number:02d}] [简中][1080p]")
        filters = {"preferred_subgroups": ["甲组", "乙组"]}
        usual, other = [release("甲组", 1), release("甲组", 2)], [release("乙组", n) for n in (1, 2, 3)]

        def picked(unusable):
            left = [row for row in usual if row not in unusable] + other
            return {row["guid"] for row in dl.pick_with_replacements(left, unusable, filters, "甲组")}
        self.assertEqual(picked([]), {"甲组-1", "甲组-2"})
        # EP03 is not out from the usual group yet, so it still waits for it.
        self.assertEqual(picked(usual[:1]), {"乙组-1", "甲组-2"})

    def test_a_stalled_download_is_replaced_by_another_group(self):
        self.open_task(25, subject_subgroups={"1": "甲组"}, items=[
            rss(1, guid="slow", title="[甲组] 测试番 [01] [简中][1080p]"),
            rss(2, title="[甲组] 测试番 [02] [简中][1080p]"),
            rss(1, guid="other", title="[乙组] 测试番 [01] [简中][1080p]")])
        self.cfg["filters"] = {"preferred_subgroups": ["甲组", "乙组"]}
        self.assertEqual(self.run_sync()["submitted_count"], 1)
        self.assertIn("other", self.saved_state()["cloud_tasks"])

    def test_recently_finished_task_still_blocks_a_duplicate(self):
        self.build(missing=(1,), items=[rss(1)], single_video=True,
                   state={"cloud_tasks": {"new": self.task(submitted_at=iso(hours=1))}})
        self.client.list_all_tasks = lambda: [{"taskId": "old-task", "status": 2, "res": "",
                                               "createTime": datetime.now().timestamp()}]
        self.assertEqual(self.run_sync()["submitted_count"], 0)

    def test_unknown_submission_is_adopted_from_the_remote_task_list(self):
        lost = self.task(task_id=None, status="submission_unknown", submitted_at=iso(hours=2))
        self.build(missing=(1,), items=[rss(1)], state={"cloud_tasks": {"lost": lost}},
                   single_video=True)
        self.client.list_all_tasks = lambda: [{
            "taskId": "remote-9", "status": 5, "res": "magnet:?xt=urn:btih:" + "c" * 40,
            "createTime": (datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()}]
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        saved = self.saved_state()["cloud_tasks"]["lost"]
        self.assertEqual((saved["task_id"], saved["status"]), ("remote-9", "running"))

    def test_unknown_submission_absent_from_remote_list_is_released(self):
        lost = self.task(task_id=None, status="submission_unknown", submitted_at=iso(hours=2))
        self.build(missing=(1,), items=[rss(1)], state={"cloud_tasks": {"lost": lost}},
                   single_video=True)
        self.assertEqual(self.run_sync()["submitted_count"], 1)

    def test_failed_remote_task_is_not_resubmitted_every_run(self):
        self.build(missing=(1,), items=[rss(1)], state={"cloud_tasks": {"guid-1": self.task()}},
                   single_video=True)
        self.client.list_all_tasks = lambda: [{"taskId": "old-task", "status": 3, "res": "",
                                               "createTime": 1}]
        self.assertEqual(self.run_sync()["submitted_count"], 0)


class SubjectSyncRecoveryTests(unittest.TestCase):
    def test_old_pending_move_still_at_source_no_longer_blocks_every_run(self):
        helper = next(cls() for name, cls in vars(dl_base).items()
                      if isinstance(cls, type) and hasattr(cls, "test_unknown_pending_move_is_read_only_on_next_run"))
        client = helper._client(folders={
            "cat-watching": [{"fileId": "folder-1", "fileName": "旧名称", "resType": 2}]})
        state = helper._state({"1": {"folder_id": "folder-1", "title": "旧名称",
                                     "category_dir": "在看", "show_dir": "旧名称"}})
        state["subject_sync"] = {"journal": [{
            "action": "move", "subject_id": "1", "folder_id": "folder-1",
            "source_category": "在看", "target_category": "看过",
            "source_parent_id": "cat-watching", "target_parent_id": "cat-watched",
            "source_name": "旧名称", "target_name": "旧名称", "title": "旧名称",
            "collection_type": 2, "status": "pending", "pending_since": iso(days=2)}]}
        dl.apply_subject_sync_actions(client, "root", [helper._action("1", "folder-1")], state, False)
        self.assertEqual(len(client.move_calls), 1)
        self.assertEqual(state["subject_locations"]["1"]["category_dir"], "看过")


class TitleParsingTests(unittest.TestCase):
    def test_numbers_in_the_show_title_are_not_episode_ranges(self):
        for title, episode in (
            ("[Sub] Mob Psycho 100 - 05 [1080p]", 5),
            ("[Sub] 86 - 07 [1080p][HEVC-10bit]", 7),
            ("[Sub] Some Show 2 - 05 [WebRip 1080p HEVC-10bit AAC]", 5),
        ):
            with self.subTest(title=title):
                self.assertTrue(dl.is_single_episode_candidate(title))
                self.assertEqual(dl.extract_episode_label(title, ""), f"EP{episode:02d}")
                self.assertEqual(dl.extract_episode_span(title), (episode, episode))

    def test_real_ranges_are_still_ranges(self):
        for title, span in (("[Sub] Show 01-12 [BDRip]", (1, 12)), ("[Sub] Show 01 - 12 [BDRip]", (1, 12)),
                            ("[Sub] Show [13-24]", (13, 24)), ("[Sub] Show 13 - 24 [BDRip]", (13, 24)),
                            ("[Sub] Show 1 - 12", (1, 12)), ("[Sub] Show 2 - 11 合集", (2, 11))):
            with self.subTest(title=title):
                self.assertEqual(dl.extract_episode_span(title), span)
                self.assertFalse(dl.is_single_episode_candidate(title))

    def test_bit_depth_is_not_an_episode_number(self):
        self.assertEqual(dl.extract_episode_span("[Sub] Show S01E05 [1080p HEVC-10bit]"), (5, 5))
        self.assertEqual(dl.extract_episode_span("[Sub] 某番 第05话 [1080p][HEVC-10bit]"), (5, 5))
        self.assertIsNone(dl.extract_episode_span("[Sub] 某剧场版 [1080p][HEVC-10bit]"))

    def test_inventory_does_not_read_the_title_number_as_the_episode(self):
        for name, expected in (
            ("[Sub] Show 2 [05][1080p].mkv", "5"), ("[Sub] Show 2 - 05 [1080p].mkv", "5"),
            ("[Sub] Mob Psycho 100 - 05 [1080p].mkv", "5"), ("[Sub] Movie [1080p][AAC 2.0].mkv", None),
            ("Show 01-12.mkv", None), ("[Sub] Show - 05v2 [1080p].mkv", "5"),
            ("[Sub] Show [12 END][1080p].mkv", "12"), ("[Sub] Show - 11.5 [1080p].mkv", "11.5"),
        ):
            with self.subTest(name=name):
                self.assertEqual(inv.parse_video_episode(name), expected)


class CloudApiTests(unittest.TestCase):
    class Response:
        def __init__(self, payload=None, status=200):
            self.payload, self.status_code = payload, status

        def json(self):
            return self.payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(str(self.status_code))

    class Session:
        def __init__(self, *responses):
            self.responses, self.calls = list(responses), []

        def request(self, method, url, **kwargs):
            self.calls.append((url, kwargs))
            return self.responses.pop(0)

        def post(self, url, **kwargs):
            return self.request("POST", url, **kwargs)

    class Credentials:
        refreshed = 0

        def get(self, refresh=False):
            self.refreshed += bool(refresh)
            return {"access_token": f"token-{self.refreshed}", "device_id": "device"}

    def test_expired_token_on_a_write_is_refreshed_and_sent_once_more(self):
        session = self.Session(self.Response(status=401),
                               self.Response({"msg": "success", "data": {"taskId": "t"}}))
        client = cloud_api.GuangYaClient({}, session=session, credential_provider=self.Credentials())
        self.assertEqual(client.create_task({})["data"]["taskId"], "t")
        self.assertEqual(session.calls[1][1]["headers"]["accessToken"], "token-1")

    def test_http_4xx_is_a_definite_rejection_but_5xx_stays_unknown(self):
        for status, code in ((400, 400), (403, 403), (502, None)):
            client = cloud_api.GuangYaClient({}, session=self.Session(self.Response(status=status)),
                                             credential_provider=self.Credentials())
            with self.subTest(status=status), self.assertRaises(cloud_api.GuangYaAPIError) as caught:
                client.create_task({})
            self.assertEqual(caught.exception.code, code)

    def test_refresh_uses_the_configured_mount(self):
        session = self.Session(self.Response({"code": 200}))
        cloud_api.AListTokenProvider(
            {"alist": {"token": "x", "guangya_mount_path": "/我的光鸭"}}, session=session,
        )._refresh_through_alist()
        self.assertEqual(session.calls[0][1]["json"]["path"], "/我的光鸭")


class InventoryResilienceTests(unittest.TestCase):
    def run_with(self, bangumi, *, cache=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        config, output, cache_path = root / "config.json", root / "library.json", root / "cache.json"
        config.write_text(json.dumps({
            "alist": {"public_url": "http://alist.test", "token": "a", "root": "/guangya/Anime"},
            "bangumi": {"username": "u", "access_token": "b"},
        }), encoding="utf-8")
        if cache:
            cache_path.write_text(json.dumps(cache), encoding="utf-8")
        _result, code = inv.run_inventory(config, output, cache_path, bangumi_client=bangumi,
                                          alist_client=inv_base.make_alist_tree())
        return code, json.loads(output.read_text(encoding="utf-8")) if output.exists() else None

    def bangumi(self, status):
        fake = inv_base.FakeBangumi([inv_base.standard_subject("9", "已下架的番")], {})

        def episodes(_subject_id):
            raise inv.InventoryError("HTTP {}".format(status), stage="bangumi_episodes",
                                     code="http_error", details={"http_status": status})
        fake.episodes = episodes
        return fake

    def show(self, payload):
        return next(s for section in payload["tree"] for s in section["shows"] if s.get("subject_id") == "9")

    def test_deleted_bangumi_subject_does_not_fail_the_whole_library(self):
        code, payload = self.run_with(self.bangumi(404))
        self.assertEqual(code, 0)
        self.assertTrue(self.show(payload)["coverage_unknown"])
        self.assertEqual(self.show(payload)["missing_eps"], [])

    def test_temporary_metadata_failure_without_cache_still_fails_closed(self):
        self.assertEqual(self.run_with(self.bangumi(503))[0], 2)

    def test_temporary_metadata_failure_falls_back_to_expired_cache(self):
        cache = {"episodes": {"9": {"fetched_at": iso(days=9), "data": [
            {"id": 91, "sort": 1, "ep": 1, "type": 0, "airdate": "2020-01-01"}]}}}
        code, payload = self.run_with(self.bangumi(503), cache=cache)
        self.assertEqual(code, 0)
        self.assertEqual(self.show(payload)["missing_eps"], ["EP01"])

    def outage(self, *, status=None):
        fake = inv_base.FakeBangumi([], {})
        asked = []

        def down(*args):
            asked.append(args)
            raise inv.InventoryError("Read timed out", stage="bangumi_collections", code="http_error",
                                     details={"http_status": status} if status else None)
        fake.collections = fake.episodes = down
        return fake, asked

    def saved_collections(self, **changes):
        return {"collections": {"username": "u", "fetched_at": iso(hours=2),
                                "data": [inv_base.standard_subject("9", "已下架的番")], **changes},
                "episodes": {"9": {"fetched_at": iso(days=9), "data": [
                    {"id": 91, "sort": 1, "ep": 1, "type": 0, "airdate": "2020-01-01"}]}}}

    def test_bangumi_outage_uses_the_last_collections_without_asking_for_every_show(self):
        fake, asked = self.outage()
        code, payload = self.run_with(fake, cache=self.saved_collections())
        self.assertEqual(code, 0)
        self.assertEqual(self.show(payload)["missing_eps"], ["EP01"])
        self.assertEqual(len(asked), 1)
        self.assertIn("collections_from_last_run", {row["code"] for row in payload["warnings"]})

    def test_old_foreign_or_missing_collections_are_not_used(self):
        for cache in (self.saved_collections(fetched_at=iso(hours=25)), self.saved_collections(username="x"),
                      self.saved_collections(data=[]), None):
            self.assertEqual(self.run_with(self.outage()[0], cache=cache)[0], 2)

    def test_a_refused_token_is_never_hidden_by_the_last_collections(self):
        self.assertEqual(self.run_with(self.outage(status=401)[0], cache=self.saved_collections())[0], 2)

    def test_a_successful_scan_saves_the_collections(self):
        cache, row = {}, inv_base.standard_subject("9", "旧番")
        inv._remember_collections(cache, "u", [{**row, "comment": "private"}], iso(hours=0))
        rows, saved = inv._collections_or_last_known(self.outage()[0], cache, "u")
        self.assertEqual({**rows[0], **row, "subject": {**rows[0]["subject"], **row["subject"]}}, rows[0])
        self.assertNotIn("comment", rows[0])
        self.assertIsNotNone(saved)

    def test_http_status_is_kept_on_the_error(self):
        with self.assertRaises(inv.InventoryError) as caught:
            inv._json_response(CloudApiTests.Response(status=404), stage="bangumi_episodes", url="u")
        self.assertEqual(caught.exception.issue["http_status"], 404)


class ReconcileRecoveryTests(unittest.TestCase):
    def reconcile_after_lost_reply(self, *, pending_since, moved=True):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        before = rec_base.make_inventory(with_subtitle=False, extra=False)
        action = rec.build_plan(before, rec_base.config(temp.name))["actions"][0]
        report = Path(temp.name) / "reconcile.json"
        report.write_text(json.dumps({"actions": [dict(
            action, state="pending", pending_step="move", pending_since=pending_since)]}), encoding="utf-8")
        after = copy.deepcopy(before)
        after["started_at"] = iso(minutes=5)
        if moved:
            # The move succeeded although its reply was lost: the next full scan
            # finds the same file ID at the target, so the action is not planned again.
            show = after["tree"][0]["shows"][0]
            episode = show["episodes"][0]
            for row in (episode, episode["present_files"][0]):
                row["relative_path"] = action["target_relative_path"]
            episode["file_name"] = action["target_name"]
            episode["present_files"][0].update(name=action["target_name"], path=action["target_relative_path"])
            node = rec._node_by_relative_path(after["inventory_root"], show["source_path"])
            node["children"] = [{"name": action["target_name"], "type": "file",
                                 "path": action["target_relative_path"], "file_id": action["file_id"]}]
        helper = next(cls() for cls in vars(rec_base).values() if isinstance(cls, type)
                      and hasattr(cls, "test_unmatched_pending_is_retained_and_blocks_new_writes"))
        return helper._run(temp.name, after, rec_base.FakeAList(), apply=True, report=report)

    def test_completed_move_seen_by_a_later_scan_unblocks_the_journal(self):
        report, code = self.reconcile_after_lost_reply(pending_since=iso(hours=3))
        self.assertEqual(code, 0, report.get("errors"))
        self.assertEqual(report["settled_pending_actions"][0]["settled_as"], "at_target")

    def test_scan_too_close_to_the_write_keeps_blocking(self):
        _report, code = self.reconcile_after_lost_reply(pending_since=iso(minutes=6))
        self.assertEqual(code, 2)


class StrmResilienceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = strm_base.config(self.root / "media", self.root / "archive")
        self.cfg = sync.validate_config(self.config)

    def test_nfo_rewritten_by_jellyfin_does_not_stop_the_library(self):
        folder = self.root / "media" / "在看" / "Foo"
        folder.mkdir(parents=True)
        original = b"<tvshow><title>Jellyfin wrote this</title></tvshow>"
        (folder / "tvshow.nfo").write_bytes(original)
        planned, _unresolved, _ = sync.build_show_plan(strm_base.inventory(strm_base.show()), self.cfg)
        sync.apply_plan(planned, self.cfg)
        self.assertEqual((folder / "tvshow.nfo").read_bytes(), original)
        self.assertTrue((folder / "EP01.strm").is_file())

    def test_jellyfin_is_only_refreshed_when_something_changed(self):
        config, inventory, report = (self.root / name for name in ("c.json", "i.json", "r.json"))
        config.write_text(json.dumps(self.config), encoding="utf-8")
        inventory.write_text(json.dumps(strm_base.inventory(strm_base.show())), encoding="utf-8")
        with mock.patch.object(sync, "refresh_jellyfin", return_value={
                "requested": True, "status_code": 204, "verified": True}) as refresh:
            for _ in range(2):
                result, code = sync.run(config, inventory, report, apply=True, now=strm_base.NOW)
                self.assertEqual(code, 0, result.get("error"))
        self.assertEqual(refresh.call_count, 1)


if __name__ == "__main__":
    unittest.main()
