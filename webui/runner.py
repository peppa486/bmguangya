"""Runs pipeline stages one at a time, on a schedule or on demand."""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .connect import GUANGYA_LOGIN, TOO_FREQUENT, alist_problem
from .settings import Settings, read_json, redact, write_private


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
STAGE_LABELS = {"scan": "扫描云盘", "download": "查找并下载", "wrappers": "整理文件夹",
                "organize": "整理剧集", "jellyfin": "更新 Jellyfin"}
SCRIPT_OF = {"scan": "library_inventory.py", "download": "bangumi_cloud_download.py",
             "wrappers": "normalize_cloud_wrappers.py", "organize": "reconcile_cloud_library.py",
             "jellyfin": "sync_library_strm.py"}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def seconds_since(value: Any) -> Optional[float]:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - parsed).total_seconds()


def parse_summary(text: str) -> dict:
    """The JSON object a stage prints last (compact line or indented block)."""
    text = text.strip()
    lines = text.splitlines()
    starts = [index for index, line in enumerate(lines) if line.startswith("{")]
    for index in reversed(starts):
        try:
            value = json.loads("\n".join(lines[index:]))
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def explain_failure(stage: str, summary: dict) -> str:
    errors = summary.get("errors") or []
    first = errors[0] if errors and isinstance(errors[0], dict) else {}
    message = " ".join(str(part) for part in (
        summary.get("message"), first.get("code"), first.get("message"), first.get("source_error_code"),
        first.get("http_status"), summary.get("error"),
        summary.get("code"), summary.get("status"), summary.get("error_type")) if part)
    where = str(first.get("stage") or "")
    if stage == "jellyfin" and "Jellyfin library refresh" in message:
        return ("播放文件已更新，但 Jellyfin 不接受登录凭据，去设置里填一个新的 API 密钥"
                if re.search(r"HTTP 40[13]", message) else "播放文件已更新，但通知 Jellyfin 失败，检查地址和密钥")
    if first.get("source_error_code") in (401, 117) or "GuangYa authentication failed" in message:
        return GUANGYA_LOGIN      # AList was asked for a new login and had none
    if first.get("source_error_code") == 127:
        return TOO_FREQUENT
    if not where.startswith("bangumi") and (known := alist_problem(message)):
        return known
    rules = (
        (r"\b401\b|\b403\b|\b117\b|authentication|denied|refused to list",
         "Bangumi 令牌失效，去设置里重新填" if where.startswith("bangumi") else "AList 登录失效，去设置里检查管理员令牌"),
        (r"subject sync|subject folder",
         "移动番剧文件夹后没等到光鸭的结果，下次运行会自动核对，不会重复移动"),
        (r"folder|directory was not found|not_found", "云盘里找不到番剧文件夹，去设置里重新选"),
        (r"runtime_limit|runtime limit", "云盘太大，这次没扫描完，下次会重试"),
        (r"stale", "云盘清单过期了，下次运行会重新扫描"),
        (r"mikan_unavailable", "Mikan 暂时连不上，下次会重试"),
        (r"submission_unknown", "有一个下载任务没收到光鸭的回复，下次会自动核对，不会重复提交"),
        (r"live_source_mismatch", "整理时文件和清单对不上，可能刚被移动过，也可能是 AList 版本太旧、不返回文件编号。没有改动它"),
        (r"api_error", "光鸭接口出错，已停止提交，下次会重试"),
        (r"tasks_refused", "光鸭暂时不收新的下载任务，下次会重试"),
        (r"pending", "上次有个文件操作结果不明，暂停整理，下次扫描后会自动核对"),
        (r"Jellyfin", "文件已更新，但通知 Jellyfin 失败，检查地址和密钥"),
        (r"http_error|request failed|Connection|Timeout|URLError|offline",
         "Bangumi 暂时连不上" if where.startswith("bangumi") else "AList 或光鸭暂时连不上"),
    )
    for pattern, text in rules:
        if re.search(pattern, message, re.I):
            return text
    return "没有完成：" + redact(message)[:160] if message else "没有完成，查看日志了解原因"


# Why nothing came of the releases someone picked.
PICK_REASONS = {
    "subtitles_do_not_match_video": "字幕是单独的文件，但和视频对不上。换一个资源",
    "batch_files_do_not_map_exactly_to_missing_episodes": "合集里的文件和缺的集对不上。换一个资源",
    "ambiguous_multi_file_torrent": "种子里分不清哪个是这一集。换一个资源",
    "unlabelled_single_source_is_not_one_video": "种子里不止一个视频。换一个资源",
    "torrent_resolve_failed": "光鸭打不开这个种子。换一个资源",
    "torrent_info_hash_missing": "光鸭打不开这个种子。换一个资源",
    "torrent_hash_already_active": "光鸭里已有同一个种子的任务，正在下载，或文件还在云盘别的位置。换一个资源",
    "batch_source_already_attempted_or_incomplete": "这个资源已经提交过了，在记录页看进度",
    "present_or_task_already_active": "选的集已经有了，或正在下载",
    "target_episode_already_present": "云盘里已经有这一集了",
    "target_folder_unverified": "暂时读不到云盘里的目标文件夹，稍后再试",
    "batch_episode_numbering_translation_unsupported": "合集的集数编号和 Bangumi 不同。改选单集资源",
    "episode_numbering_unmapped_or_ambiguous": "集数编号和 Bangumi 对不上。换一个资源",
    "mikan_request_failed": "Mikan 暂时连不上，稍后再试",
    "inventory_episode_numbering_unusable": "集数编号和 Bangumi 对不上，没法判断缺哪几集",
    "inventory_subject_missing_or_ambiguous": "认不出它在云盘里的文件夹，或 Bangumi 的集数信息不完整",
}


def explain_picks(summary: dict) -> str:
    """One line for a run that downloaded only some, or none, of the picks."""
    codes = [str(row.get("reason")) for row in (summary.get("unresolved") or []) + (summary.get("skipped") or [])]
    return next((PICK_REASONS[code] for code in codes if code in PICK_REASONS), "")


def describe(stage: str, summary: dict, preview: bool) -> str:
    if stage == "scan":
        counts = summary.get("counts") or {}
        return f"共 {counts.get('cloud_video_files', 0)} 个视频，缺 {counts.get('missing_episodes', 0)} 集"
    if stage == "download":
        count = summary.get("planned_count" if preview else "submitted_count", 0)
        text = (f"可下载 {count} 项" if preview else f"新提交 {count} 个下载") if count else "没有新的可下载内容"
        if summary.get("refused_count"):
            text += f"，另有 {summary['refused_count']} 个光鸭没收，下次再试"
        return text + ("（Bangumi 连不上，用的是上次读到的收藏）" if summary.get("collections_read_at") else "")
    if stage == "wrappers":
        count = summary.get("planned_count" if preview else "done_count", 0)
        return f"{'将' if preview else '已'}处理 {count} 个文件夹" if count else "不需要处理"
    if stage == "organize":
        count = (summary.get("action_counts") or {}).get("planned" if preview else "done", 0)
        return f"{'将整理' if preview else '整理了'} {count} 个文件" if count else "不需要整理"
    stats = summary.get("planned_strm_count", 0)
    return f"{'将收录' if preview else '已收录'} {stats} 集"


class Busy(RuntimeError):
    pass


class Runner:
    HISTORY = 60

    def __init__(self, settings: Settings):
        self.settings = settings
        self.state_path = settings.data_dir / "app-state.json"
        saved = read_json(self.state_path, {})
        saved = saved if isinstance(saved, dict) else {}
        self.history: list[dict] = saved.get("history") or []
        self.results: dict[str, dict] = saved.get("results") or {}
        for run in self.history:
            if run.get("status") == "running":
                run.update(status="stopped", message="程序重启，这次运行中断了")
        self.last_finished: Optional[str] = saved.get("last_finished")
        self.current: Optional[dict] = None
        self.log: collections.deque = collections.deque(maxlen=600)
        self.lock = threading.RLock()
        self.process: Optional[subprocess.Popen] = None
        self.stopping = False
        self.closed = threading.Event()

    # --- schedule ---------------------------------------------------------
    def next_run(self) -> Optional[str]:
        app = self.settings.values["app"]
        if not app["configured"] or not app["interval_minutes"]:
            return None
        if not self.last_finished:
            return now_iso()
        base = dt.datetime.fromisoformat(self.last_finished)
        return (base + dt.timedelta(minutes=app["interval_minutes"])).isoformat(timespec="seconds")

    def schedule_forever(self) -> None:
        while not self.closed.wait(5):
            due = self.next_run()
            # The first run is always started by hand.
            if self.last_finished and due and self.current is None and (seconds_since(due) or -1) >= 0:
                try:
                    self.start("scheduled")
                except Busy:
                    pass

    # --- control ----------------------------------------------------------
    def start(self, kind: str, *, subject_id: str = "", title: str = "",
              guids: Optional[list[str]] = None, search: str = "") -> dict:
        """kind: scheduled | auto | preview | scan | show"""
        with self.lock:
            if self.current is not None:
                raise Busy("正在运行，等它结束再试")
            app = self.settings.get()["app"]
            preview = kind == "preview" or (kind == "scheduled" and app["mode"] == "preview")
            self.stopping = False
            self.log.clear()
            self.current = {"id": str(int(time.time() * 1000)), "kind": kind, "preview": preview,
                            "title": title, "started_at": now_iso(), "status": "running", "stages": []}
            run = self.current
        threading.Thread(target=self._run, args=(run, subject_id, guids or [], search), daemon=True).start()
        return run

    def stop(self) -> None:
        with self.lock:
            if self.current is None:
                return
            self.stopping = True
            if self.process is not None and self.process.poll() is None:
                # Safe at any point: every cloud write is journaled before it is
                # sent and checked again on the next run.
                self.process.terminate()

    def close(self) -> None:
        self.closed.set()
        self.stop()

    # --- execution --------------------------------------------------------
    def _run(self, run: dict, subject_id: str, guids: list[str], search: str) -> None:
        try:
            self._stages(run, subject_id, guids, search)
            bad = [row for row in run["stages"] if row["status"] == "failed"]
            run["status"] = "stopped" if self.stopping else "failed" if bad else "done"
            run["message"] = "已手动停止" if self.stopping else (
                bad[0]["message"] if bad else self._headline(run))
        except Exception as exc:  # keep the scheduler alive whatever happens
            run.update(status="failed", message="程序内部错误：" + type(exc).__name__)
            self._write_log(repr(exc))
        finally:
            with self.lock:
                run["finished_at"] = now_iso()
                if run["kind"] != "show":
                    self.last_finished = run["finished_at"]
                write_private(self.settings.data_dir / "last-run.log",
                              "\n".join(self.log) + "\n")
                self.history.insert(0, run)
                del self.history[self.HISTORY:]
                self.current = None
                self.process = None
                self._save()

    @staticmethod
    def _headline(run: dict) -> str:
        rows = {row["stage"]: row["message"] for row in run["stages"] if row["status"] == "done"}
        return rows.get("download") or rows.get("scan") or "完成"

    def _save(self) -> None:
        write_private(self.state_path, json.dumps({
            "history": self.history, "results": self.results, "last_finished": self.last_finished,
        }, ensure_ascii=False))

    def _stages(self, run: dict, subject_id: str, guids: list[str], search: str = "") -> None:
        values = self.settings.get()
        app, preview = values["app"], run["preview"]

        if run["kind"] == "show":
            overrides = {"download_subject_ids": [subject_id], "selected_guids": guids, "selected_search": search}
            if self._inventory_age() > 450 and not self._stage(run, "scan"):
                return
            self._stage(run, "download", overrides=overrides)
            return
        if not self._stage(run, "scan") or run["kind"] == "scan":
            return
        self._stage(run, "download")
        if app["organize"] and self._fresh_scan(run):
            if self._stage(run, "wrappers"):
                self._stage(run, "organize")
        if app["jellyfin"] and self._fresh_scan(run):
            self._stage(run, "jellyfin")

    def _inventory_age(self) -> float:
        payload = read_json(self.settings.path_of("inventory"), {})
        age = seconds_since((payload or {}).get("generated_at"))
        return float("inf") if age is None else age

    def _fresh_scan(self, run: dict) -> bool:
        """Make sure the snapshot shows the cloud as it is now.

        A scan of a large library is slow, so it is repeated only when a stage
        since the last one moved (or may have moved) something, or it is getting old.
        """
        if self.stopping:
            return False
        changed = False
        for row in run["stages"]:
            if row["stage"] == "scan":
                changed = False
            elif not run["preview"]:
                result = row["result"]
                changed = changed or row["status"] == "failed" or bool(
                    result.get("sync_actions") or (result.get("action_counts") or {}).get("done"))
        if changed or self._inventory_age() > 450:
            return self._stage(run, "scan")
        return True

    def _stage(self, run: dict, stage: str, *, overrides: Optional[dict] = None) -> bool:
        if self.stopping:
            return False
        preview = run["preview"]
        row = {"stage": stage, "label": STAGE_LABELS[stage], "status": "running",
               "started_at": now_iso(), "message": "", "result": {}}
        run["stages"].append(row)
        self._write_log(f"── {row['label']}{'（预览）' if preview else ''}")
        config = self.settings.data_dir / "run-config.json"
        values = {**self.settings.get(), **(overrides or {}), "progress_in_dry_run": True}
        write_private(config, json.dumps(values, ensure_ascii=False))
        command = [sys.executable, str(SCRIPTS / SCRIPT_OF[stage]), "--config", str(config)]
        if stage == "scan":
            command += ["--output", str(self.settings.path_of("inventory"))]
        else:
            command.append("--dry-run" if preview else "--apply")
            if stage != "download":
                report = {"wrappers": self.settings.data_dir / "wrappers-report.json",
                          "organize": self.settings.path_of("reconcile_report"),
                          "jellyfin": self.settings.path_of("strm_report")}[stage]
                if preview:
                    # Never let a preview replace the journal of real writes.
                    report = report.with_name(report.stem + ".preview.json")
                command += ["--inventory", str(self.settings.path_of("inventory")), "--report", str(report)]
        try:
            code, output = self._execute(command)
        finally:
            config.unlink(missing_ok=True)
        summary = parse_summary(output)
        ok = code == 0
        row.update(status="stopped" if self.stopping else "done" if ok else "failed",
                   finished_at=now_iso(),
                   message=describe(stage, summary, preview) if ok else explain_failure(stage, summary))
        if ok and (overrides or {}).get("selected_guids") and (reason := explain_picks(summary)):
            row["message"] = f"{row['message']}，另有没下载的：{reason}" if summary.get("submitted_count") else f"没有下载：{reason}"
        self._write_log(row["message"])
        # The full download result feeds the to-do page; history keeps the gist.
        if stage != "scan" and summary and run["kind"] != "show":
            self.results[stage] = {**summary, "at": now_iso(), "preview": preview}
        row["result"] = {key: summary[key] for key in (
            "submitted", "planned", "submitted_count", "planned_count", "done_count", "action_counts",
            "daily_quota_used", "daily_quota_limit", "skip_reasons") if key in summary}
        row["result"]["sync_actions"] = len(summary.get("sync_actions") or [])
        return ok and not self.stopping

    def _execute(self, command: list[str]) -> tuple[int, str]:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with self.lock:
            if self.stopping:
                return 1, ""
            self.process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", cwd=str(SCRIPTS), creationflags=flags,
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"})
            process = self.process

        def follow_errors() -> None:
            for line in process.stderr:
                self._write_log(line.rstrip())
        reader = threading.Thread(target=follow_errors, daemon=True)
        reader.start()
        kept = []
        for line in process.stdout:
            if line.startswith('{"event":'):
                continue   # live progress is read from its own file
            kept.append(line)
        code = process.wait()
        reader.join(5)
        process.stdout.close()
        process.stderr.close()
        return code, "".join(kept)

    def _write_log(self, line: str) -> None:
        if line:
            self.log.append(dt.datetime.now().strftime("%H:%M:%S ") + redact(line)[:500])

    # --- view -------------------------------------------------------------
    def progress(self) -> Optional[dict]:
        run = self.current
        if run is None or not run["stages"]:
            return None
        stage = run["stages"][-1]
        if stage["stage"] == "scan":
            data = read_json(self.settings.path_of("inventory_progress"), {}) or {}
            if (seconds_since(data.get("updated_at")) or 0) > (seconds_since(stage["started_at"]) or 0):
                return {"text": "正在连接"}
            done, found = data.get("directories_completed") or 0, data.get("directories_discovered") or 0
            if not found:
                return {"text": "正在读取 Bangumi 收藏"}
            return {"text": f"已扫描 {done} / {found} 个文件夹", "done": done, "total": found}
        if stage["stage"] == "download":
            data = read_json(self.settings.path_of("download_progress"), {}) or {}
            if data.get("current_show") and (seconds_since(data.get("updated_at")) or 0) <= (
                    seconds_since(stage["started_at"]) or 0):
                return {"text": data["current_show"], "done": data.get("current_subject"),
                        "total": data.get("total_subjects")}
        return {"text": stage["label"]}
