"""Connection checks used by the setup guide. Every message is user-facing."""
from __future__ import annotations

import json
import re
from typing import Any

import requests

from .settings import SettingsError, redact


TIMEOUT = 15
GUANGYA_LOGIN = "光鸭登录已失效。到 AList 后台的“存储”里编辑光鸭云盘，重新登录后再试"
# What AList answers when it is fine itself but the drive behind it is not.
TOO_FREQUENT = "光鸭限制了访问频率，过几分钟再试"
ALIST_PROBLEMS = (
    (r"invalid_grant|refresh[ _]token", GUANGYA_LOGIN),
    (r"object not found|path not found", "云盘里找不到这个文件夹，可能被移动、改名或删除了"),
    (r"storage not found|failed get storage", "AList 里找不到光鸭存储，它可能被删除、停用或换了挂载路径"),
    (r"permission denied|permission is not enough", "AList 账号没有权限，要用管理员令牌"),
    (r"too many requests|rate limit|操作过于频繁", TOO_FREQUENT),
    (r"deadline exceeded|i/o timeout|connection re(?:fused|set)|no such host|TLS handshake",
     "AList 连不上光鸭云盘，检查 AList 所在机器的网络，稍后再试"),
)


def alist_problem(message: str) -> str:
    """A readable reason for an error AList passed on, or "" if it is not a known one."""
    return next((text for pattern, text in ALIST_PROBLEMS if re.search(pattern, message, re.I)), "")


def _call(label: str, method: str, url: str, **kwargs: Any) -> requests.Response:
    try:
        response = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.Timeout:
        raise SettingsError(f"{label}没有响应，检查地址和网络") from None
    except (requests.RequestException, ValueError):
        raise SettingsError(f"连不上{label}，检查地址是否写对、服务是否开着") from None
    if response.status_code in (401, 403):
        raise SettingsError(f"{label}拒绝了登录，令牌可能填错或已过期")
    if response.status_code >= 400:
        raise SettingsError(f"{label}返回了错误 {response.status_code}")
    return response


def _json(label: str, response: requests.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise SettingsError(f"这个地址不像是{label}") from None


def bangumi(values: dict) -> dict:
    cfg = values["bangumi"]
    if not cfg["access_token"]:
        raise SettingsError("先填 Bangumi 令牌")
    me = _json("Bangumi", _call("Bangumi", "GET", cfg["base_url"].rstrip("/") + "/v0/me", headers={
        "Authorization": "Bearer " + cfg["access_token"], "User-Agent": cfg["user_agent"]}))
    if not me.get("username"):
        raise SettingsError("Bangumi 没有返回用户名")
    return {"username": me["username"], "nickname": me.get("nickname") or me["username"]}


def _alist(values: dict, path: str, *, body: dict | None = None, token: str = "") -> Any:
    label = "AList"
    response = _call(label, "GET" if body is None else "POST", values["alist"]["api_base"] + path,
                     headers={"Authorization": token} if token else {}, **({} if body is None else {"json": body}))
    payload = _json(label, response)
    if not isinstance(payload, dict) or payload.get("code") != 200:
        code = payload.get("code") if isinstance(payload, dict) else None
        if code in (401, 403):
            raise SettingsError("AList 拒绝了登录，需要管理员令牌")
        message = str((payload or {}).get("message") or code)
        raise SettingsError(alist_problem(message)
                            or "AList 出错了，先到 AList 里看看光鸭云盘能不能打开。原因：" + redact(message)[:120])
    return payload.get("data")


def _alist_token(values: dict) -> str:
    cfg = values["alist"]
    if not cfg["api_base"]:
        raise SettingsError("先填 AList 地址")
    if cfg["token"]:
        return cfg["token"]
    if not cfg["username"] or not cfg["password"]:
        raise SettingsError("先填 AList 管理员令牌")
    data = _alist(values, "/api/auth/login", body={"username": cfg["username"], "password": cfg["password"]})
    return str((data or {}).get("token") or "")


def alist(values: dict) -> dict:
    """List mounted storages, GuangYa ones first."""
    data = _alist(values, "/api/admin/storage/list", token=_alist_token(values))
    mounts = []
    for row in (data or {}).get("content") or []:
        try:
            addition = json.loads(row.get("addition") or "{}")
        except (TypeError, ValueError):
            addition = {}
        driver = str(row.get("driver") or "")
        mounts.append({
            "path": row.get("mount_path"), "driver": driver, "disabled": bool(row.get("disabled")),
            "guangya": bool("guangya" in driver.lower() or "光鸭" in driver
                            or (addition.get("access_token") and addition.get("device_id"))),
        })
    if not any(row["guangya"] for row in mounts):
        raise SettingsError("AList 连上了，但没找到光鸭云盘。先在 AList 里添加光鸭存储")
    return {"mounts": sorted(mounts, key=lambda row: (not row["guangya"], str(row["path"])))}


def folders(values: dict, path: str) -> dict:
    path = "/" + str(path or "").strip("/")
    data = _alist(values, "/api/fs/list", token=_alist_token(values),
                  body={"path": path, "password": "", "page": 1, "per_page": 500, "refresh": False})
    return {"path": path, "folders": sorted(
        str(row.get("name")) for row in (data or {}).get("content") or [] if row.get("is_dir"))}


def make_folder(values: dict, path: str) -> None:
    _alist(values, "/api/fs/mkdir", token=_alist_token(values), body={"path": path})


def rename(values: dict, path: str, name: str) -> None:
    _alist(values, "/api/fs/rename", token=_alist_token(values), body={"path": path, "name": name})


def jellyfin(values: dict) -> dict:
    cfg = values["jellyfin"]
    if not cfg["base_url"] or not cfg["token"]:
        raise SettingsError("先填 Jellyfin 地址和 API 密钥")
    info = _json("Jellyfin", _call("Jellyfin", "GET", cfg["base_url"] + "/System/Info",
                                   headers={"Authorization": f'MediaBrowser Token="{cfg["token"]}"'}))
    return {"name": info.get("ServerName") or "Jellyfin", "version": info.get("Version")}


def mikan(values: dict) -> dict:
    _call("Mikan", "GET", values["mikan"]["base_url"], headers={"User-Agent": values["mikan"]["user_agent"]})
    return {}


CHECKS = {"bangumi": bangumi, "alist": alist, "jellyfin": jellyfin, "mikan": mikan}
