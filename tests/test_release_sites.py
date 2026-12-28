"""Searching several release sites, and telling a show from others with similar names."""
import copy
import hashlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]

import release_sites as sites  # noqa: E402
import test_pipeline_hardening as base  # noqa: E402
from bangumi_mikan_qb_sync import normalize_mikan_title, split_season  # noqa: E402

dl = base.dl


def anime(name_cn, date="2010-01-01", *, name="", platform="TV", aliases=()):
    return {"name_cn": name_cn, "name": name, "date": date, "platform": platform,
            "infobox": [{"key": "别名", "value": [{"v": alias} for alias in aliases]}]}


def names(own, *others):
    return sites.ShowNames(sites.ShowNames.learn(own, list(others)))


LION = anime("3月的狮子", "2016-10-08", name="3月のライオン", aliases=["3-gatsu no Lion", "三月的狮子"])
LION_2 = anime("3月的狮子 第二季", "2017-10-14", name="3月のライオン 第2シリーズ", aliases=["3-gatsu no Lion 2nd Season"])


class SpellingTests(unittest.TestCase):
    def test_one_season_written_in_many_ways(self):
        for text in ("番 第二季", "番 第2季", "番 第2期", "番 S2", "番 S02E05", "番 2nd Season", "番 Season 2", "番 第2シリーズ"):
            self.assertEqual(split_season(text)[1], 2, text)
        self.assertEqual(split_season("番 第十一季")[1], 11)
        for text in ("番", "番 第2部分", "番 第2集", "SS2"):
            self.assertIsNone(split_season(text)[1], text)

    def test_mikan_entries_match_in_any_spelling(self):
        self.assertEqual(normalize_mikan_title("3月的狮子 第二季"), normalize_mikan_title("三月的狮子 第2季"))
        self.assertNotEqual(normalize_mikan_title("3月的狮子 第二季"), normalize_mikan_title("三月的狮子"))

    def test_a_search_tries_the_other_spellings(self):
        plain, seasonal = sites.search_words(["3月的狮子 第二季"])
        self.assertEqual(plain, ["3月的狮子", "三月的狮子"])
        self.assertIn("三月的狮子 第2季", seasonal)
        self.assertEqual(sites.search_words(["一拳超人"])[0], ["一拳超人"])
        self.assertEqual(sites.search_words(["辉夜大小姐-超级浪漫-"])[0], ["辉夜大小姐 超级浪漫"])


class WhichShowTests(unittest.TestCase):
    def check(self, show, yes=(), no=()):
        for title in yes:
            self.assertTrue(show.fits(title), title)
        for title in no:
            self.assertFalse(show.fits(title), title)

    def test_seasons_are_told_apart(self):
        second = ["【西农YUI汉化组】★十月新番【三月的狮子/3-gatsu no Lion 2】第22话 END GB简体 720P MP4",
                  "[深影字幕组][三月的狮子 / 三月のライオン][第2季][第21集][720p]", "[X] 三月的狮子 第二季 3-gatsu no Lion S2 [01-22]"]
        first = ["[千夏字幕组][三月的狮子_3-gatsu no Lion][第01話]", "[X] 3-gatsu no Lion - 05 [1080p]"]
        never = ["[X][三月的狮子 真人版][01]", "[X][三月的狮子外传][01]", "[X][三月的狮子][第3季][01]",
                 "[X][三月的狮子 第一季+第二季][合集]"]
        self.check(names(LION_2, LION), second, first + never)
        self.check(names(LION, LION_2), first, second + never)

    def test_sequels_with_a_name_of_their_own(self):
        show = names(anime("犬夜叉", aliases=["Inuyasha"]), anime("犬夜叉 完结篇"), anime("犬夜叉 天下霸道之剑", platform="剧场版"))
        self.check(show, ["[X][犬夜叉][001-167][GB]", "[X][犬夜叉 Inuyasha][第33话]"],
                   ["[X][犬夜叉 完结篇][01]", "[X][犬夜叉][完结篇][01]", "[X][剧场版][犬夜叉][天下霸道之剑]", "[X][半妖的夜叉姬][01]"])
        geass, r2 = anime("Code Geass 反叛的鲁路修"), anime("Code Geass 反叛的鲁路修R2")
        self.check(names(geass, r2), ["[X][Code Geass 反叛的鲁路修][01]"],
                   ["[X][Code Geass 反叛的鲁路修 R2][01]", "[X][Code Geass 反叛的鲁路修][R2][01]"])
        self.check(names(r2, geass), ["[X][Code Geass 反叛的鲁路修 R2][01]"], ["[X][Code Geass 反叛的鲁路修][01]"])

    def test_a_number_in_the_name_is_not_a_first_season(self):
        album, second = anime("白色相簿", name="WHITE ALBUM"), anime("白色相簿2", name="WHITE ALBUM2")
        title = "[7³ACG] 白色相簿2/White Album 2 S01 | 01-13 [简繁字幕]"
        self.check(names(album, second), ["[X][白色相簿 / White Album][01]"], [title])
        self.check(names(second, album), [title], ["[X][白色相簿][01]"])

    def test_a_sequel_written_with_times_two(self):
        show = names(anime("无头骑士异闻录", name="デュラララ!!", aliases=["Durarara!!", "無頭騎士異聞錄"]), anime("无头骑士异闻录×2 承"))
        self.check(show, ["[X][无头骑士异闻录/Durarara!!][05][简体]"],
                   ["【X】【無頭騎士異聞錄/DuRaRaRa!!x2】【BDRip】", "[X][无头骑士异闻录×2 DURARARA!!×2][05][简体]"])

    def test_a_season_only_an_alias_mentions(self):
        show = names(anime("辉夜大小姐想让我告白-超级浪漫-", name="かぐや様", aliases=["辉夜大小姐想让我告白 第三季"]),
                     anime("辉夜大小姐想让我告白～天才们的恋爱头脑战～"))
        self.check(show, ["[X][辉夜大小姐想让我告白 第三季][05]", "[X][辉夜大小姐想让我告白-超级浪漫-][05]"],
                   ["[X][辉夜大小姐想让我告白][05]", "[X][辉夜大小姐想让我告白 第二季][05]"])

    def test_names_with_separators_in_them(self):
        self.check(names(anime("Fate/Zero")), ["[X][Fate/Zero][01]"], ["[X][Fate/stay night][01]"])
        self.check(names(anime("乱马1/2", "1989-04-15")), ["[X][乱马1/2][01]"], ["[X][乱马1/2 第三季][01]"])

    def test_same_name_twice_is_left_to_a_person(self):
        self.assertTrue(names(anime("银魂'"), anime("银魂")).shared)
        self.assertFalse(names(anime("银魂"), anime("银魂", platform="剧场版")).shared)
        self.assertFalse(names(LION, LION_2).shared)

    def test_when_it_was_posted(self):
        def day(text):
            return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        show = names(LION, LION_2)
        self.assertFalse(show.fits("[X][三月的狮子][01]", day("2016-09-01")))
        self.assertTrue(show.fits("[X][三月的狮子][01]", day("2016-10-10")))
        # It may just as well be the second season, whose first weeks these are.
        self.assertFalse(show.fits("[X][三月的狮子][01]", day("2017-10-16")))


class SitesTests(unittest.TestCase):
    def test_what_each_site_answers(self):
        digest = hashlib.sha1(b"x").hexdigest()
        feed = ('<rss><channel><item><title>甲</title><link>http://share.dmhy.org/1</link>'
                '<pubDate>Sun, 08 Apr 2018 23:30:00 +0800</pubDate>'
                f'<enclosure url="magnet:?xt=urn:btih:{digest}&amp;dn="/></item></channel></rss>').encode()
        with mock.patch.object(sites, "request", return_value=feed):
            row = sites.Sites({}).dmhy("甲")[0]
        self.assertEqual(row["torrent_url"], f"https://dl.dmhy.org/2018/04/08/{digest}.torrent")
        self.assertEqual(row["guid"], "dmhy:" + digest)
        self.assertEqual(sites.info_hash("magnet:?xt=urn:btih:QCOSNYTOJYGVEGUNDIF2FOUAGNFUFGDO&dn="),
                         "809d26e26e4e0d521a8d1a0ba2ba80334b42986e")

    def test_a_site_that_is_down_does_not_hide_the_others(self):
        site = sites.Sites({})
        down = mock.Mock(side_effect=TimeoutError)
        with mock.patch.object(site, "dmhy", down), mock.patch.object(sites, "PAUSE_SECONDS", 0), \
                mock.patch.object(site, "acgrip", return_value=[{"title": "[X] 甲乙 [01]", "guid": "a"}]), \
                mock.patch.object(site, "all_of_mikan", return_value=[{"title": "[X]甲乙[01]", "guid": "m"}]):
            for _ in range(4):
                rows, missing = site.search(["甲乙"])
        self.assertEqual([row["guid"] for row in rows], ["m"], "one release was listed twice")
        self.assertEqual(missing, ["动漫花园"])
        self.assertEqual(down.call_count, 2)


class DownloadTests(base.DownloaderFixture):
    """The download step with a Mikan entry that lacks what the other sites have."""

    def sites(self, *titles, similar=(), **kwargs):
        self.build(single_video=True, **kwargs)
        self.cfg["search_more_sites"] = True
        self.searches = []
        rows = [{"guid": f"dmhy:{index}", "title": title, "published": None, "torrent_url": f"https://example.com/{index}.torrent"}
                for index, title in enumerate(titles)]

        def search(_sites, words):
            self.searches.append(words)
            return rows, self.down
        self.down = []
        for target, value in (("Sites.search", search),):
            patch = mock.patch.object(dl.Sites, target.split(".")[1], value)
            patch.start()
            self.addCleanup(patch.stop)
        dl.BangumiClient.with_similar_names = lambda _self, _id, _title: (anime("测试番", "2020-01-01"), list(similar))

    def test_missing_episodes_come_from_other_sites_once_a_day(self):
        self.sites("[甲] 测试番 [02] [简中]", "[甲] 测试番外传 [03] [简中]", "[甲] 测试番 第二季 [03] [简中]", missing=(1, 2, 3), items=[rss for rss in [base.rss(1)]])
        self.assertEqual([row["episode_key"] for row in self.run_sync()["submitted"]], ["EP01", "EP02"])
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertEqual(len(self.searches), 1)

    def test_a_person_asking_for_the_show_searches_again(self):
        self.sites("[甲] 测试番 [02] [简中]", missing=(1,), items=[])
        self.run_sync()
        self.cfg["download_subject_ids"] = ["1"]
        self.run_sync()
        self.assertEqual(len(self.searches), 2)

    def test_only_an_answer_from_some_site_counts_as_a_search(self):
        for down, kept in ((["ACG.RIP"], True), (["Mikan", "动漫花园", "ACG.RIP"], False)):
            self.sites(missing=(1,), items=[])
            self.down = down
            self.run_sync()
            self.assertEqual("1" in self.saved_state()["site_searches"], kept)

    def resolve(self, *files):
        """Every torrent holds these files; GuangYa omits the index of the first."""
        rows = [{"fileName": name, **({"fileIndex": index} if index else {})} for index, name in enumerate(files)]
        hashes = iter(range(1, 99))
        self.client.resolve_torrent = lambda _url: {"data": {"btResInfo": {
            "infoHash": f"{next(hashes):040x}", "subfiles": copy.deepcopy(rows)}}}

    def test_the_first_file_of_a_torrent_can_be_chosen(self):
        self.build(missing=(1, 2), items=[base.rss(9, title="[X] 测试番 [01-02合集] [简中]")])
        self.cfg["max_batch_episode_span"] = 52
        self.resolve("[X] 测试番 [01].mkv", "[X] 测试番 [02].mkv")
        self.assertEqual(self.run_sync()["submitted_count"], 1)
        self.assertEqual(self.client.submitted[0]["fileIndexes"], [0, 1])

    def fallback(self, *titles, **kwargs):
        self.sites(*titles, missing=(1,), items=[], **kwargs)
        self.cfg["subtitle_fallback"] = True
        self.cfg["filters"] = {"require_keywords_any": ["简", "CHS", "GB"],
                               "exclude_keywords": ["BIG5", "粤语", "外挂", "CHT", "繁体", "繁中"]}
        self.resolve("[X] 测试番 [01].mkv", "[X] 测试番 [01].sc.ass", "[X] 测试番 [01].tc.ass", "readme.txt")

    TITLES = ["[丁] 测试番 [01] [繁体外挂]", "[丙] 测试番 [01] [繁体内嵌]", "[乙] 测试番 [01] [简体外挂字幕]", "[甲] 测试番 [01] [简体内嵌]"]

    def test_subtitles_are_tried_in_order(self):
        self.assertEqual([dl.subtitle_rank(title, {}) for title in self.TITLES], [4, 3, 2, 1])
        for title in ("[VCB] 测试番 [01] [1080p]", "[X] 测试番 [01] [日语外挂字幕]"):
            self.assertIsNone(dl.subtitle_rank(title, {}))
        for count, wanted in ((1, "丁"), (2, "丙"), (3, "乙")):
            self.fallback(*self.TITLES[:count])
            if wanted == "丙":
                self.resolve("a.mkv")
            self.assertEqual([row["title"][1] for row in self.run_sync()["submitted"]], [wanted])
        self.fallback(*self.TITLES)
        self.resolve("a.mkv")
        self.assertEqual([row["title"][1] for row in self.run_sync()["submitted"]], ["甲"])

    def test_separate_subtitles_are_downloaded_with_the_video(self):
        self.fallback(self.TITLES[2])
        self.run_sync()
        payload = self.client.submitted[0]
        self.assertEqual(sorted(payload["fileIndexes"]), [0, 1, 2])
        self.assertEqual(payload["newName"], "测试番 EP01", "several files arrive in a folder")

    def test_separate_subtitles_that_do_not_belong_to_the_video(self):
        for files in (("[X] 测试番 [01].mkv", "[X] 测试番 [02].ass"), ("[X] 测试番 [01].mkv", "readme.txt"),
                      ("video.mkv", "video.ass")):
            self.fallback(self.TITLES[2])
            self.resolve(*files)
            self.assertEqual(self.run_sync()["skip_reasons"], {"subtitles_do_not_match_video": 1}, files)

    def test_simplified_that_turns_out_to_have_separate_files_waits_for_its_turn(self):
        self.fallback(self.TITLES[3])
        self.assertEqual(self.run_sync()["skip_reasons"], {"external_subtitles_not_supported": 1})
        self.assertEqual(self.run_sync()["submitted_count"], 1)

    def test_an_airing_show_waits_for_simplified_subtitles(self):
        self.fallback(self.TITLES[1])
        with mock.patch.object(dl, "is_subject_airing", return_value=True):
            self.assertEqual(self.run_sync()["submitted_count"], 0)

    def test_extras_of_a_disc_are_not_episodes(self):
        for title in ("【X】★BD特典[番][01][720P][简体]", "[X][番][映像特典][02][GB]", "[X] 番 特典 01 [简体]"):
            self.assertFalse(dl.is_single_episode_candidate(title), title)
        for title in ("[X][番][01][附特典][简体]", "[X][番][01+特典][简体]", "[X][番][01][附BD特典]", "[X][番][01][简体]"):
            self.assertTrue(dl.is_single_episode_candidate(title), title)

    def refuse(self, *turns):
        """GuangYa turns these submissions down, counted from 0."""
        accept, seen = self.client.create_task, []

        def create_task(payload):
            seen.append(payload)
            if len(seen) - 1 in turns:
                raise dl.GuangYaAPIError("no", code=352, detail="任务太多")
            return accept(payload)
        self.client.create_task = create_task
        return accept

    def test_guangya_takes_no_more_tasks(self):
        self.sites(*(f"[X] 测试番 [{n:02d}] [简体]" for n in range(1, 7)), missing=range(1, 7), items=[])
        accept = self.refuse(2, 3, 4, 5)
        summary = self.run_sync()
        self.assertEqual((summary["status"], summary["submitted_count"], summary["refused_count"]), ("tasks_refused", 2, 3))
        self.assertEqual(summary["refusal"], {"code": 352, "message": "任务太多"})
        self.assertEqual(self.saved_state()["unusable_sources"], {}, "nothing is wrong with the releases")
        self.client.create_task = accept
        self.assertEqual(self.run_sync()["submitted_count"], 4, "searched again at once")

    def test_single_refusals_do_not_stop_the_run(self):
        self.sites(*(f"[X] 测试番 [{n:02d}] [简体]" for n in range(1, 8)), missing=range(1, 8), items=[])
        self.refuse(0, 2, 4)
        summary = self.run_sync()
        self.assertEqual((summary["submitted_count"], summary["refused_count"]), (4, 3))
        self.assertEqual(len(self.saved_state()["unusable_sources"]), 3)

    def test_two_episodes_in_one_file_are_not_one_episode(self):
        for title in ("【X】【番】【第11+12话】【GB】", "[X][番][11&12][简]"):
            self.assertFalse(dl.is_single_episode_candidate(title))
        self.assertTrue(dl.is_single_episode_candidate("[X&Y][番][11][简+繁]"))

    def test_nothing_is_searched_when_mikan_has_it_all(self):
        self.sites("[甲] 测试番 [02] [简中]", missing=(1, 2))
        self.assertEqual(self.run_sync()["submitted_count"], 2)
        self.assertEqual(self.searches, [])

    def test_a_show_with_a_namesake_is_not_downloaded_by_name(self):
        self.sites("[甲] 测试番 [01] [简中]", similar=[anime("测试番", "2001-01-01")], missing=(1,), items=[])
        self.assertEqual(self.run_sync()["submitted_count"], 0)
        self.assertEqual(self.searches, [])

    def test_the_same_dead_torrent_from_another_site_is_passed_over(self):
        self.sites("[甲] 测试番 [01] [简中]", "[乙] 测试番 [01] [简中]", missing=(1,), items=[], state={
            "cloud_tasks": {"dead": {"subject_id": "1", "episode_keys": ["EP01"], "status": "failed", "task_id": "t",
                                     "target_name": "EP01.mkv", "info_hash": f"{1:040x}"}},
            "unusable_sources": {"dead": {"until": (datetime.now(timezone.utc) + timedelta(hours=9)).isoformat()}}})
        self.assertEqual(self.run_sync()["skip_reasons"], {"same_torrent_failed": 1})


if __name__ == "__main__":
    unittest.main()
