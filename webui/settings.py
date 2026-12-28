"""Runtime configuration: one JSON file, edited only through the web UI."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Optional


SECRET_KEYS = {"access_token", "token", "password", "password_hash"}

DEFAULTS: dict[str, Any] = {
    "app": {
        "mode": "preview",            # preview | auto
        "interval_minutes": 60,       # 0 turns the schedule off
        "organize": True,
        "jellyfin": False,
        "configured": False,
    },
    "tracked_collection_types": [1, 2, 3, 4, 5],
    "download_collection_types": [3, 1],
    "max_new_cloud_tasks_per_run": 40,
    "daily_cloud_task_quota": 1000,
    "max_batch_episode_span": 52,
    "limit_airing_subjects_to_latest": False,
    "search_more_sites": True,
    "subtitle_fallback": True,
    "ignored_subject_ids": [],
    "bangumi": {"base_url": "https://api.bgm.tv", "username": "", "access_token": "",
                "user_agent": "bmguangya/2.0 (https://github.com/peppa486/bmguangya)"},
    "alist": {"api_base": "", "public_url": "", "root": "", "stream_mount": "",
              "guangya_mount_path": "", "token": "", "username": "", "password": "",
              "max_workers": 4, "timeout_seconds": 60},
    "guangya": {"root_dir": ""},
    "mikan": {"base_url": "https://mikanani.me", "user_agent": "bmguangya/2.0",
              "max_candidates_per_show": 12, "subject_overrides": {}},
    "filters": {
        "preferred_subgroups": [
            "喵萌奶茶屋&LoliHouse", "喵萌奶茶屋", "LoliHouse", "千夏字幕组", "桜都字幕组", "SweetSub",
            "北宇治字幕组", "豌豆字幕组", "幻樱字幕组", "霜庭云花Sub", "绿茶字幕组", "Nekomoe kissaten",
            "Lilith-Raws", "ANi"],
        "require_keywords_any": ["简", "CHS", "GB"],
        "exclude_keywords": ["BIG5", "粤语", "外挂", "CHT", "繁体", "繁中"],
        "prefer_resolutions": ["1080p", "2160p", "720p"],
    },
    "inventory": {"cloud_source": "guangya_direct", "freshness_ttl_seconds": 900,
                  "max_runtime_seconds": 2700, "progress_interval_seconds": 2},
    "reconcile": {"organize_unassigned": False, "normalize_video_named_directories": True,
                  "collapse_verified_duplicate_directories": False},
    "strm": {"include_review_directories": False},
    "jellyfin": {"base_url": "", "token": ""},
    "network_timeout_seconds": 30,
}

# What the browser may change. Paths of internal state files are not in here.
EDITABLE = {
    "app": {"mode", "interval_minutes", "organize", "jellyfin"},
    "bangumi": {"username", "access_token"},
    "alist": {"api_base", "public_url", "root", "guangya_mount_path", "token", "username", "password"},
    "mikan": {"base_url"},
    "filters": set(DEFAULTS["filters"]),
    "reconcile": {"organize_unassigned", "collapse_verified_duplicate_directories"},
    "jellyfin": {"base_url", "token"},
    None: {"download_collection_types", "max_new_cloud_tasks_per_run", "media_root", "search_more_sites",
           "subtitle_fallback"},
}


_SECRETS = re.compile(
    r"(?i)(bearer\s+|(?:access[_-]?token|refresh[_-]?token|token|password|secret|authorization)"
    r"[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s,&\"'}]+")
_URL_LOGIN = re.compile(r"(?i)(https?://)[^/@\s]+@")


def redact(text: str) -> str:
    return _URL_LOGIN.sub(r"\1***@", _SECRETS.sub(r"\1***", text))


class SettingsError(ValueError):
    """A message that can be shown to the user as it is."""


def _merge(base: dict, extra: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict) and key != "subject_overrides":
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _url(value: Any, label: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if text and not text.startswith(("http://", "https://")):
        text = "http://" + text
    if "@" in text.split("//", 1)[-1].split("/", 1)[0]:
        raise SettingsError(f"{label}里不要写用户名和密码")
    return text


def _whole(value: Any, label: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise SettingsError(f"{label}要填整数") from None
    if not low <= number <= high:
        raise SettingsError(f"{label}要在 {low} 到 {high} 之间")
    return number


class Settings:
    def __init__(self, data_dir: Path, config_path: Optional[Path] = None):
        self.data_dir = data_dir.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = (config_path or self.data_dir / "config.json").resolve()
        self.lock = threading.RLock()
        saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.values = self._complete(saved)

    def _complete(self, saved: dict) -> dict:
        values = _merge(DEFAULTS, saved)
        if saved and "configured" not in (saved.get("app") or {}):
            # A config.json written by hand for the systemd version.
            values["app"]["configured"] = bool(values["bangumi"]["access_token"] and values["alist"]["root"])
            values["app"]["jellyfin"] = bool(saved.get("media_root") and values["jellyfin"]["base_url"])
        data = self.data_dir
        for key, name in (("state_path", "state.json"), ("inventory_path", "library.json"),
                          ("progress_path", "sync-progress.json"), ("report_path", "strm-report.json")):
            values.setdefault(key, str(data / name))
        values.setdefault("archive_root", str(data / "archive"))
        values.setdefault("media_root", "")
        values["inventory"].setdefault("output", values["inventory_path"])
        values["inventory"].setdefault("progress_path", str(data / "library.progress.json"))
        values["reconcile"].setdefault("report", str(data / "reconcile-report.json"))
        values.setdefault("cache", {}).setdefault("path", str(data / "episodes-cache.json"))
        values["dry_run"] = False
        # In a container "localhost" is the container itself; its image sets this.
        values["alist"]["api_base"] = values["alist"]["api_base"] or os.environ.get("BMGUANGYA_ALIST", "")
        return values

    def get(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.values)

    def path_of(self, name: str) -> Path:
        values = self.values
        return Path({
            "inventory": values["inventory_path"], "state": values["state_path"],
            "download_progress": values["progress_path"],
            "inventory_progress": values["inventory"]["progress_path"],
            "reconcile_report": values["reconcile"]["report"], "strm_report": values["report_path"],
        }[name])

    def save(self, values: Optional[dict] = None) -> None:
        with self.lock:
            if values is not None:
                self.values = values
            write_private(self.path, json.dumps(self.values, ensure_ascii=False, indent=2))

    def public(self) -> dict:
        """Settings for the browser; secrets are reduced to whether they are set."""
        values = self.get()
        result: dict[str, Any] = {}
        for section, keys in EDITABLE.items():
            source = values if section is None else values[section]
            shown = {key: ({"set": bool(source.get(key))} if key in SECRET_KEYS else source.get(key))
                     for key in keys}
            if section is None:
                result.update(shown)
            else:
                result[section] = shown
        result["app"]["configured"] = values["app"]["configured"]
        result["mikan"]["subject_overrides"] = values["mikan"]["subject_overrides"]
        result["ignored_subject_ids"] = values["ignored_subject_ids"]
        return result

    def merged(self, patch: dict) -> dict:
        """Current values plus a validated browser patch. Empty secrets mean "keep"."""
        values = self.get()
        if not isinstance(patch, dict):
            raise SettingsError("设置内容格式不对")
        for section, changes in patch.items():
            if section in EDITABLE and isinstance(changes, dict):
                allowed, target = EDITABLE[section], values[section]
            elif section in EDITABLE[None]:
                allowed, target, changes = EDITABLE[None], values, {section: changes}
            else:
                raise SettingsError(f"不认识的设置：{section}")
            for key, value in changes.items():
                if key not in allowed:
                    raise SettingsError(f"不认识的设置：{key}")
                if key in SECRET_KEYS:
                    if isinstance(value, str) and value.strip():
                        target[key] = value.strip()
                    continue
                target[key] = value
        return self._validated(values)

    @staticmethod
    def _validated(values: dict) -> dict:
        app, alist = values["app"], values["alist"]
        if app["mode"] not in ("preview", "auto"):
            raise SettingsError("运行方式只能是预览或自动")
        app["interval_minutes"] = _whole(app["interval_minutes"], "运行间隔", 0, 10080)
        if 0 < app["interval_minutes"] < 15:
            raise SettingsError("运行间隔最短 15 分钟，填 0 表示不定时运行")
        for key in ("organize", "jellyfin"):
            app[key] = bool(app[key])
        for key in ("organize_unassigned", "collapse_verified_duplicate_directories"):
            values["reconcile"][key] = bool(values["reconcile"][key])
        alist["api_base"] = _url(alist["api_base"], "AList 地址")
        alist["public_url"] = _url(alist["public_url"], "播放地址")
        alist["base_url"] = alist["api_base"]
        values["jellyfin"]["base_url"] = _url(values["jellyfin"]["base_url"], "Jellyfin 地址")
        values["mikan"]["base_url"] = _url(values["mikan"]["base_url"], "Mikan 地址") or "https://mikanani.me"
        values["bangumi"]["username"] = str(values["bangumi"]["username"] or "").strip()
        values["max_new_cloud_tasks_per_run"] = _whole(
            values["max_new_cloud_tasks_per_run"], "每次最多下载", 1, 1000)
        for key in ("search_more_sites", "subtitle_fallback"):
            values[key] = bool(values[key])
        kinds = values["download_collection_types"]
        if not isinstance(kinds, list) or any(kind not in (1, 2, 3) for kind in kinds):
            raise SettingsError("下载范围只能选在看、想看、看过")
        values["download_collection_types"] = [kind for kind in (3, 1, 2) if kind in kinds]
        for key in values["filters"]:
            rows = values["filters"][key]
            if not isinstance(rows, list):
                raise SettingsError("筛选条件要是列表")
            values["filters"][key] = list(dict.fromkeys(str(row).strip() for row in rows if str(row).strip()))

        mount, root = (("/" + str(alist[key] or "").strip().strip("/")) for key in ("guangya_mount_path", "root"))
        if root != "/":
            below = root[len(mount.rstrip("/")):].strip("/")
            if mount == "/" or not root.startswith(mount + "/") or "/" in below:
                raise SettingsError("番剧文件夹要直接放在光鸭挂载目录下面")
            if "/" in mount.strip("/"):
                raise SettingsError("光鸭在 AList 里要挂载成一级目录，例如 /guangya")
            alist.update(guangya_mount_path=mount, root=root, stream_mount=mount.strip("/"))
            values["guangya"]["root_dir"] = below
        media = str(values.get("media_root") or "").strip()
        if media and not Path(media).is_absolute():
            raise SettingsError("媒体库目录要填完整路径")
        values["media_root"] = media
        if app["jellyfin"]:
            for value, label in ((values["jellyfin"]["base_url"], "Jellyfin 地址"), (media, "媒体库目录"),
                                 (values["jellyfin"].get("token") or values["jellyfin"].get("db_path"), "Jellyfin API 密钥"),
                                 (alist["public_url"], "播放地址"), (alist["username"], "AList 播放账号"),
                                 (alist["password"], "AList 播放密码")):
                if not value:
                    raise SettingsError(f"接入 Jellyfin 还缺：{label}")
        return values


def write_private(path: Path, text: str) -> None:
    """Atomically write a file only its owner can read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
