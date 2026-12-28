"""Turns pipeline files into what the pages show."""
from __future__ import annotations

import re
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from .settings import Settings, SettingsError, read_json


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bangumi_cloud_download as downloads  # noqa: E402
import bangumi_mikan_qb_sync as mikan_site  # noqa: E402
import release_sites  # noqa: E402


TASK_LABELS = {"submitted": "等待中", "running": "下载中", "submitting": "核对中",
               "submission_unknown": "核对中", "remote_finished_waiting_for_file": "已下好，等待入库",
               "completed": "已入库", "failed": "下载失败", "rejected": "光鸭拒绝了",
               "quota_rejected": "超出当日额度", "file_missing": "没找到文件", "stalled": "太久没下完，会换资源"}

SUBTITLES = {2: "简体外挂", 3: "繁体", 4: "繁体外挂"}
FORMATS = {"movie": "剧场版", "ova": "OVA", "oad": "OAD"}

# code -> (title, what it means / what to do, action offered on the page)
PROBLEMS = {
    "mikan_match_not_confident": ("没找到能自动下载的资源", "Mikan 没有它的条目，也没搜到能确定是它、又符合偏好的资源。可以选一次条目，或自己搜资源。", "match"),
    "same_title_exists": ("有同名的番，没有自动下载", "另有一部番和它同名，光看标题分不清。自己选资源。", "releases"),
    "mikan_override_id_title_unverified": ("选过的 Mikan 条目对不上了", "条目可能改名，重新选一次。", "match"),
    "mikan_override_conflicts_with_subject": ("选过的 Mikan 条目季度不一致", "确认是同一季后重新选一次。", "match"),
    "mikan_override_verification_failed": ("暂时无法核对 Mikan 条目", "Mikan 连不上，下次运行会重试。", None),
    "mikan_request_failed": ("Mikan 暂时连不上", "下次运行会重试。", None),
    "inventory_subject_missing_or_ambiguous": ("分不清云盘里哪个文件夹是它", "云盘里有同名文件夹，或有两部番同名。选一次以后就能认出来。", "folder"),
    "inventory_episode_numbering_unusable": ("集数编号对不上", "Bangumi 和文件的集数编号方式不同，为避免下错已暂停下载。", None),
    "subject_folder_move_blocked": ("文件夹没法移动", "目标位置已有同名文件夹，或原文件夹不见了。在云盘里处理好后会自动继续。", None),
    "subtitles_do_not_match_video": ("外挂字幕和视频对不上", "种子里没有和视频同名的字幕文件，会自动换别的资源再试。", "releases"),
    "same_torrent_failed": ("种子之前下载失败过", "别的站也是同一个种子，会换别的资源再试。", "releases"),
    "torrent_resolve_failed": ("种子打不开", "会自动换别的资源再试。", "releases"),
    "ambiguous_multi_file_torrent": ("种子里分不清哪个是这一集", "会自动换别的资源再试。", "releases"),
    "batch_files_do_not_map_exactly_to_missing_episodes": ("合集里的文件和缺的集对不上", "可以手动选单集资源。", "releases"),
    "batch_episode_numbering_translation_unsupported": ("合集的集数编号方式不同", "可以手动选单集资源。", "releases"),
    "file_missing": ("下载完成但没找到文件", "可能被删除或改名，会换别的资源重新下载。", "releases"),
    "coverage_unknown": ("集数信息不完整", "Bangumi 的集数资料有缺或编号重叠，无法判断缺哪几集。", None),
    "ambiguous": ("分不清云盘里哪个文件夹是它", "云盘里有同名文件夹，或有两部番同名。选一次以后就能认出来。", "folder"),
    "duplicate_episode": ("同一集有多个文件", "保留想要的那个，其他的移走。", None),
    "duplicate_content_variants": ("同一集有不同版本", "各版本都留着，没有自动取舍。删掉不要的即可。", None),
    "duplicate_content_unverified": ("疑似重复，但无法确认", "文件缺少校验信息，没有自动处理。", None),
    "unpaired_subtitle": ("字幕找不到对应的视频", "把字幕改成和视频一样的文件名就能配上。", None),
    "target_conflict": ("目标位置已有同名文件", "删掉或改名其中一个。", None),
    "live_target_conflict": ("目标位置已有同名文件", "删掉或改名其中一个。", None),
    "duplicate_target": ("两个文件会改成同一个名字", "保留一个，另一个移走。", None),
    "ambiguous_unclaimed_directory": ("认不出的文件夹", "不知道它是哪部番。在文件夹名末尾加上 [bgm-条目编号] 就能认出来。", None),
    "release_title_unconfirmed": ("不确定是不是这部番的文件", "文件名里是发布组写的标题，可能是别的季或别的番，所以没有改名。确认没错的话，把它改名成 EP01 这样的集数；放错了就移走。", None),
    "special_as_episode": ("特别篇的编号和正片撞了", "它是特别篇，不会改成正片的集数。可以改名成 SP01 这样。", None),
    "unmatched_extra": ("多出来的文件", "Bangumi 里没有这一集。", None),
    "duplicate_local_title": ("两个番剧文件夹同名", "媒体库里只收录了第一个，把另一个改名。", None),
    "different_bangumi_id_at_local_path": ("媒体库文件夹被别的番占用", "删掉媒体库里的旧文件夹后会重新生成。", None),
}
# Reported by every run and not something a person has to act on.
QUIET = {"external_subtitles_not_supported", "unmanaged_nfo_kept", "bangumi_episode_coverage_unknown", "ambiguous_show_preserved",
         "unmapped_cloud_video", "ordinary_extra_without_bangumi_id", "out_of_range_episode",
         "duplicate_episode_mapping", "incomplete_show_inventory", "present_or_task_already_active",
         "target_episode_already_present", "torrent_hash_already_active", "target_folder_unverified",
         "torrent_info_hash_missing", "episode_numbering_unmapped_or_ambiguous",
         "batch_source_already_attempted_or_incomplete",
         # Not in the cloud yet, shown elsewhere, or settled by the next scan.
         "unmatched_subject", "episodes_missing", "show_directory_missing", "ambiguous_subject",
         "duplicate_subject", "show_not_confidently_matched", "live_source_mismatch", "source_tree_mismatch",
         "pending_action_not_in_new_plan", "inconsistent_evidence", "unchanged", "out_of_range_not_confident"}


def _files(rows: Any) -> list[dict]:
    return [{"name": row.get("name"), "path": row.get("relative_path"), "size": row.get("size")}
            for row in rows or [] if isinstance(row, dict)]


class Library:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.Lock()
        self.stamp: Any = None
        self.cached: dict = {}

    def snapshot(self) -> dict:
        path = self.settings.path_of("inventory")
        try:
            info = path.stat()
        except OSError:
            return {}
        with self.lock:
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self.stamp:
                self.cached = read_json(path, {}) or {}
                self.stamp = stamp
            return self.cached

    def shows(self) -> list[dict]:
        ignored = set(self.settings.values["ignored_subject_ids"])
        result = []
        for section in self.snapshot().get("tree") or []:
            for show in section.get("shows") or []:
                subject_id = show.get("subject_id")
                if not subject_id:
                    continue
                result.append({
                    "id": subject_id, "name": show.get("name"), "category": section.get("category"),
                    "type": show.get("collection_type"), "ignored": subject_id in ignored,
                    "total": show.get("total_eps"), "present": show.get("present_eps_count") or 0,
                    "missing": len(show.get("missing_eps") or []), "upcoming": len(show.get("future_eps") or []),
                    "problem": bool(show.get("ambiguous") or show.get("coverage_unknown")),
                })
        return result

    def find(self, subject_id: str) -> tuple[str, dict]:
        for section in self.snapshot().get("tree") or []:
            for show in section.get("shows") or []:
                if show.get("subject_id") == subject_id:
                    return section.get("category") or "", show
        raise SettingsError("清单里没有这部番，先扫描一次云盘")

    def show(self, subject_id: str) -> dict:
        category, show = self.find(subject_id)
        tasks = self.tasks(subject_id)
        by_episode: dict[str, dict] = {}
        for task in tasks:
            if task["status"] not in downloads.EPISODE_FREE_STATUSES:
                for key in task["episodes"]:
                    by_episode.setdefault(key, task)
        episodes = []
        for row in show.get("episodes") or []:
            key = row.get("episode_key")
            task = by_episode.get(key)
            state = ("present" if row.get("present") else "downloading" if task else "missing"
                     if row.get("missing") else "upcoming" if row.get("air_state") == "future" else "unknown")
            episodes.append({"key": key, "title": row.get("name_cn") or row.get("name") or "",
                             "airdate": row.get("airdate"), "state": state,
                             "extra": row.get("episode_id") is None,
                             "task": task["label"] if task else None,
                             "files": _files(row.get("present_files"))})
        values = self.settings.values
        return {"id": subject_id, "name": show.get("name"), "category": category,
                "folder": show.get("source_path"), "episodes": episodes, "tasks": tasks[:30],
                "candidates": self.candidates(subject_id),
                "ignored": subject_id in values["ignored_subject_ids"], "mikan": self.mapping(subject_id),
                "problem": ("ambiguous" if show.get("ambiguous") else
                            "coverage_unknown" if show.get("coverage_unknown") else None)}

    def candidates(self, subject_id: str) -> list[str]:
        """Folders that might be this show, relative to the anime folder."""
        paths = (self.snapshot().get("matching") or {}).get("ambiguous_paths") or {}
        return paths.get(subject_id) or []

    # --- tasks ------------------------------------------------------------
    def state(self) -> dict:
        value = read_json(self.settings.path_of("state"), {})
        return value if isinstance(value, dict) else {}

    def tasks(self, subject_id: str = "") -> list[dict]:
        rows = []
        for task in (self.state().get("cloud_tasks") or {}).values():
            if not isinstance(task, dict) or (subject_id and str(task.get("subject_id")) != subject_id):
                continue
            status = str(task.get("status") or "")
            rows.append({"subject_id": str(task.get("subject_id") or ""), "show": task.get("show"),
                         "episodes": task.get("episode_keys") or [task.get("episode_key")],
                         "title": task.get("source_title"), "status": status,
                         "label": TASK_LABELS.get(status, "状态未知"), "at": task.get("submitted_at")})
        return sorted(rows, key=lambda row: str(row["at"] or ""), reverse=True)

    # --- Mikan ------------------------------------------------------------
    def mapping(self, subject_id: str) -> Optional[dict]:
        override = self.settings.values["mikan"]["subject_overrides"].get(subject_id)
        if override:
            return {"id": override["bangumi_id"], "title": override["title"], "manual": True}
        state = self.state()
        found = (state.get("subject_to_mikan") or {}).get(subject_id)
        return {"id": found, "title": (state.get("subject_to_mikan_title") or {}).get(subject_id) or "",
                "manual": False} if found else None

    def _site(self) -> Any:
        return mikan_site.MikanClient(self.settings.values["mikan"])

    def search_mikan(self, query: str) -> list[dict]:
        query = query.strip()
        if not query:
            return []
        link = re.search(r"/Home/Bangumi/(\d+)", query, re.I)
        if link:
            return [{"id": link.group(1), "title": f"Mikan 条目 {link.group(1)}"}]
        try:
            return [{"id": row["bangumi_id"], "title": row["title"]}
                    for row in self._site().search_bangumi([query])]
        except Exception:
            raise SettingsError("Mikan 暂时连不上，稍后再试") from None

    def releases(self, subject_id: str, query: str = "") -> dict:
        """What the show's Mikan entry offers or, with a query, what all release sites have."""
        _category, show = self.find(subject_id)
        mapping = self.mapping(subject_id)
        if not mapping and not query:
            return {"mikan": None, "releases": []}
        state = self.state()
        values = self.settings.values
        names = release_sites.ShowNames((state.get("show_names") or {}).get(subject_id)
                                        or release_sites.ShowNames.learn({"name": show.get("name")}, []))
        try:
            items = (downloads.search_by_hand(
                release_sites.Sites(values, only_mikan=not values["search_more_sites"]), state, subject_id, query)
                if query else self._site().fetch_rss_items(str(mapping["id"])))
        except Exception:
            raise SettingsError(("资源站" if query else "Mikan ") + "暂时连不上，稍后再试") from None
        filters = values["filters"]
        missing = downloads.missing_episode_map(show)
        used = {str(guid): TASK_LABELS.get(str(task.get("status")), "")
                for guid, task in (state.get("cloud_tasks") or {}).items() if isinstance(task, dict)}
        rows = []
        for item in items:
            title = item["title"]
            accepted, score, _reasons = mikan_site.score_item(title, filters)
            span = downloads.extract_episode_span(title)
            single = downloads.is_single_episode_candidate(title)
            if single:
                key = downloads.candidate_inventory_episode_key(
                    {**item, "episode_key": "" if span else "single"}, show)
                keys = [key] if key else []
            else:
                keys = [f"EP{n:02d}" for n in range(span[0], span[1] + 1)] if span else []
            season = names.season_doubt(title) if query else ""
            if season == "other":
                keys = []
            rank = downloads.subtitle_rank(title, filters)
            rows.append({
                "subtitles": SUBTITLES.get(rank), "rank": 1 if accepted else rank or 5,
                "guid": item["guid"], "site": item.get("site"), "season": season, "title": title, "episodes": keys, "batch": not single,
                "needed": sum(key in missing for key in keys), "recommended": accepted, "score": score,
                "format": FORMATS.get(mikan_site._explicit_format(title) or ""),
                "group": mikan_site.extract_subgroup(title, filters), "used": used.get(str(item["guid"])),
            })
        # What fills the most gaps first, films and OVAs after the show itself.
        rows.sort(key=lambda row: (not row["needed"], bool(row["season"]), bool(row["format"]), -row["needed"], row["episodes"][:1] or ["~"], row["rank"], -row["score"]))
        return {"mikan": mapping, "releases": rows[:500]}

    # --- to-do ------------------------------------------------------------
    def todo(self, results: dict) -> list[dict]:
        """One entry per show and problem, with only things a person can settle."""
        ignored = set(self.settings.values["ignored_subject_ids"])
        found: dict[tuple, dict] = {}
        names = {}

        def add(code: str, subject_id: Any, name: Any, detail: Any = None) -> None:
            subject_id = str(subject_id or "")
            if code in QUIET or subject_id in ignored:
                return
            title, help_text, action = PROBLEMS.get(code, ("需要看一下", "程序不确定怎么处理，所以没有动它。", None))
            if action and not subject_id:
                action = None
            entry = found.setdefault((subject_id or str(name), title), {
                "code": code, "subject_id": subject_id, "name": names.get(subject_id) or name or "未归类的文件",
                "title": title, "help": help_text, "action": action, "details": []})
            if detail and detail not in entry["details"]:
                entry["details"].append(str(detail))

        clear = set()    # found without doubt by the latest scan
        for section in self.snapshot().get("tree") or []:
            for show in section.get("shows") or []:
                if show.get("subject_id"):
                    names[show["subject_id"]] = show.get("name")
                    if not show.get("ambiguous"):
                        clear.add(show["subject_id"])
        for section in self.snapshot().get("tree") or []:
            for show in section.get("shows") or []:
                if show.get("ambiguous") and show.get("subject_id"):
                    for path in self.candidates(show["subject_id"]) or [None]:
                        add("ambiguous", show["subject_id"], show.get("name"), path)
                elif show.get("coverage_unknown") and show.get("subject_id") and show.get("source_path"):
                    add("coverage_unknown", show["subject_id"], show.get("name"))
        download = results.get("download") or {}
        for row in download.get("unresolved") or []:
            if (row.get("reason") == "inventory_subject_missing_or_ambiguous"
                    and str(row.get("subject_id")) in clear):
                continue
            add(str(row.get("reason")), row.get("subject_id"), row.get("title"))
        for row in download.get("skipped") or []:
            add(str(row.get("reason")), row.get("subject_id"), None, row.get("episode_key"))
        for row in download.get("missing_files") or []:
            add("file_missing", row.get("subject_id"), row.get("show"), row.get("target_name"))
        preview = (results.get("organize") or {}).get("preview")
        path = self.settings.path_of("reconcile_report")
        report = read_json(path.with_name(path.stem + ".preview.json") if preview else path, {}) or {}
        for row in report.get("unresolved") or []:
            add(str(row.get("code")), row.get("subject_id"), row.get("show_name"),
                row.get("relative_path") or row.get("file_name") or row.get("episode_key"))
        for row in report.get("actions") or []:
            if row.get("state") == "blocked":
                add(str((row.get("blocked") or {}).get("code")), row.get("subject_id"), row.get("show_name"),
                    row.get("source_relative_path"))
        for row in (results.get("jellyfin") or {}).get("unresolved") or []:
            add(str(row.get("reason")), None, row.get("subject"))
        order = {"match": 0, "folder": 1, "releases": 2, None: 3}
        return sorted(found.values(), key=lambda row: (order[row["action"]], row["title"], str(row["name"])))
