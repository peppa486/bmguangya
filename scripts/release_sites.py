"""Releases beyond a show's own Mikan entry: 动漫花园, ACG.RIP and all of Mikan.

Older shows often have no Mikan entry, or one that lacks episodes. A site search
answers with anything that contains the words, so an automatic download also
needs ``ShowNames.fits``: the release must carry one of the show's own names and
its season, and nothing may point to another show.
"""
from __future__ import annotations

import base64
import http.client
import re
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from bangumi_mikan_qb_sync import (  # type: ignore
    MikanClient, _explicit_format, _subject_format, canonical_title, request, same_digits,
    seasons_in, split_season,
)

DEFAULT_URLS = {"dmhy": "https://share.dmhy.org", "dmhy_files": "https://dl.dmhy.org", "acgrip": "https://acg.rip"}
CHINA = timezone(timedelta(hours=8))
PAUSE_SECONDS = 2.0        # between two requests to the same site
TIMEOUT_SECONDS = 15
CHINESE_DIGITS = "零一二三四五六七八九"
ROMAN = {2: "ii", 3: "iii", 4: "iv"}


# --- what to search for ---------------------------------------------------
def _other_digits(text: str) -> str:
    """三月 for 3月 and the other way round; sites match the characters as typed."""
    if re.search(r"(?<!\d)[1-9](?!\d)", text):
        return re.sub(r"(?<!\d)[1-9](?!\d)", lambda m: CHINESE_DIGITS[int(m[0])], text)
    return re.sub(r"[一二三四五六七八九]", lambda m: str(CHINESE_DIGITS.index(m[0])), text)


def _plain(text: str) -> str:
    """Words only: 动漫花园 does not answer when a word has a hyphen at its end."""
    text = unicodedata.normalize("NFKC", text)
    return " ".join("".join(c if c.isalnum() or c == "'" else " " for c in text).split())


def search_words(names: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(names without season, names with the season written in different ways)."""
    plain: List[str] = []
    seasonal: List[str] = []
    for name in names:
        base, season = split_season(name)
        base = _plain(base)
        if len(base) < 2:
            continue
        spellings = [base]
        # Only before a unit: 一拳超人 is never written 1拳超人.
        if re.search(r"[1-9一二三四五六七八九](?=[月日年人])", base):
            spellings.append(_other_digits(base))
        plain += spellings
        if season and season < 10 and not re.search(r"[ぁ-ヿ]", base):
            for spelling in spellings:
                seasonal += [f"{spelling} 第{season}季", f"{spelling} 第{CHINESE_DIGITS[season]}季"]
    return list(dict.fromkeys(plain)), list(dict.fromkeys(seasonal))


# --- the sites ------------------------------------------------------------
def _published(value: Any) -> Optional[datetime]:
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=CHINA)


def info_hash(value: Any) -> str:
    """The hexadecimal hash in a magnet link; 动漫花园 writes it in base 32."""
    match = re.search(r"urn:btih:([0-9A-Fa-f]{40}|[A-Za-z2-7]{32})(?![0-9A-Za-z])", str(value or ""))
    if not match:
        return ""
    return match[1].lower() if len(match[1]) == 40 else base64.b32decode(match[1].upper()).hex()


class Sites:
    def __init__(self, cfg: dict, only_mikan: bool = False):
        self.only_mikan = only_mikan
        self.count = 1 if only_mikan else 3
        self.failures: Dict[str, int] = {}
        self.asked: Dict[str, float] = {}
        self.mikan = MikanClient(cfg.get("mikan") or {})
        self.headers = {"User-Agent": self.mikan.user_agent}
        self.urls = {**DEFAULT_URLS, **(cfg.get("site_urls") or {})}

    def _items(self, url: str) -> List[ET.Element]:
        return ET.fromstring(request(url, headers=self.headers, timeout=TIMEOUT_SECONDS, attempts=1)).findall("./channel/item")

    def dmhy(self, words: str) -> List[dict]:
        rows = []
        for item in self._items(f"{self.urls['dmhy']}/topics/rss/rss.xml?keyword={urllib.parse.quote(words)}"):
            enclosure = item.find("enclosure")
            digest = info_hash(enclosure.get("url") if enclosure is not None else "")
            when = _published(item.findtext("pubDate"))
            if not digest or not when:
                continue
            # The torrent file is stored under the day it was posted in China.
            day = when.astimezone(CHINA).strftime("%Y/%m/%d")
            rows.append({"guid": "dmhy:" + digest, "title": (item.findtext("title") or "").strip(), "site": "动漫花园",
                         "page_url": (item.findtext("link") or "").strip(), "published": when,
                         "torrent_url": f"{self.urls['dmhy_files']}/{day}/{digest}.torrent"})
        return rows

    def acgrip(self, words: str) -> List[dict]:
        rows = []
        for item in self._items(f"{self.urls['acgrip']}/.xml?term={urllib.parse.quote(words)}"):
            enclosure = item.find("enclosure")
            link = (item.findtext("link") or "").strip()
            url = enclosure.get("url", "").strip() if enclosure is not None else ""
            if link and url:
                rows.append({"guid": "acgrip:" + link.rstrip("/").rsplit("/", 1)[-1], "site": "ACG.RIP",
                             "title": (item.findtext("title") or "").strip(), "page_url": link,
                             "published": _published(item.findtext("pubDate")), "torrent_url": url})
        return rows

    def all_of_mikan(self, words: str) -> List[dict]:
        return [{**row, "site": "Mikan", "published": _published(row.get("published"))}
                for row in self.mikan.search_rss_items(words)]

    def search(self, names: Iterable[str]) -> Tuple[List[dict], List[str]]:
        """Everything the sites have under these names, and the sites that did not answer."""
        plain, seasonal = search_words(names)
        # 动漫花园 answers with 500 at once; the others need the season to get past newer
        # ones. ACG.RIP stops answering for a while after a handful of quick requests.
        plans = (("Mikan", self.all_of_mikan, (seasonal[:4] + plain)[:5]), ("动漫花园", self.dmhy, plain[:3]),
                 ("ACG.RIP", self.acgrip, (seasonal[:1] + plain)[:2]))[:1 if self.only_mikan else None]

        def ask(plan: tuple) -> Tuple[List[dict], bool]:
            name, site, words = plan
            rows: List[dict] = []
            if self.failures.get(name, 0) >= 2:
                return rows, False      # Out of reach today; do not wait for it again.
            for word in words:
                time.sleep(max(0.0, self.asked.get(name, 0.0) + PAUSE_SECONDS - time.monotonic()))
                self.asked[name] = time.monotonic()
                try:
                    rows += site(word)
                except (OSError, http.client.HTTPException, ET.ParseError, ValueError):
                    self.failures[name] = self.failures.get(name, 0) + 1
                    return rows, False
            return rows, True

        with ThreadPoolExecutor(len(plans)) as pool:
            answers = list(pool.map(ask, plans))
        found: Dict[str, dict] = {}
        for rows, _ok in answers:
            for row in rows:
                # The same release is usually posted on several sites.
                found.setdefault("".join(row["title"].split()).casefold(), row)
        return list(found.values()), [plan[0] for plan, (_rows, ok) in zip(plans, answers) if not ok]


# --- is it this show? -----------------------------------------------------
_BRACKETS = re.compile(r"[\[\]()【】「」『』《》〈〉{}★☆]")
_NOT_ANIME = re.compile(r"真人|日剧|日劇|live.?action|漫画|小说|小說|\bost\b|原声|音乐集|\bpv\b", re.I)
# What may stand next to a name without naming something else.
_FILLER = re.compile(
    r"第?\s*\d{1,3}(?:\s*[-~]\s*\d{1,3})?\s*(?:v\d)?\s*(?:话|話|集|回)?(?:\s*(?:v\d|end|fin|完))*|end|fin|全集|合集|tv(?:版|动画|動畫)?"
    r"|\d{1,2}月(?:新番|番)?|新番|bd(?:rip)?|web(?:rip|-?dl)?|\d{3,4}p|简体|简中|简日|双语|内嵌|内封|gb|chs|mp4|mkv")


def _aliases(subject: dict) -> List[str]:
    names = [subject.get("name_cn"), subject.get("name")]
    for row in subject.get("infobox") or []:
        if isinstance(row, dict) and row.get("key") in ("中文名", "别名"):
            value = row.get("value")
            names += [part.get("v") if isinstance(part, dict) else part
                      for part in (value if isinstance(value, list) else [value])]
    return list(dict.fromkeys(str(name).strip() for name in names if name and str(name).strip()))


def _season(subject: dict) -> int:
    return next((season for name in (subject.get("name_cn"), subject.get("name"))
                 if (season := split_season(name or "")[1])), 1)


def _usable(key: str) -> bool:
    return not key.isdigit() and len(key) >= (4 if key.isascii() else 2)


class ShowNames:
    """The names of one show, and those of other shows it could be mistaken for."""

    def __init__(self, known: dict):
        self.names: List[str] = known["names"]
        self.season: int = known["season"]
        self.date: Optional[str] = known.get("date")
        self.format: Optional[str] = known.get("format")
        self.others: List[dict] = known.get("others") or []
        # Kaguya's third season is called 超级浪漫, and only an alias says 第三季.
        self.by_season: Dict[int, set] = {}
        for name in self.names:
            base, season = split_season(name)
            key = canonical_title(base)
            season = season or self.season
            taken = any(key in other["keys"] and other["season"] == season for other in self.others)
            if _usable(key) and (season == self.season or self.season == 1 and not taken):
                self.by_season.setdefault(season, set()).add(key)
        self.keys = self.by_season.get(self.season, set())
        # Longest first, so that a short name never eats part of a longer one.
        self.patterns = [re.compile(r"[\W_]*".join(map(re.escape, key)))
                         for key in sorted(set().union(*self.by_season.values()), key=len, reverse=True)]
        self.tails = set()
        for other in self.others:
            for key in other["keys"]:
                for own in self.keys:
                    if key != own and own in key:
                        self.tails |= {tail for tail in key.split(own) if len(tail) > 1 and not tail.isdigit()}
        own_text = " ".join(sorted(self.keys))
        self.tails = {tail for tail in self.tails if tail not in own_text}

    @staticmethod
    def learn(subject: dict, similar: List[dict]) -> dict:
        """Condense what Bangumi knows of the show and similar names into what is kept between runs."""
        names = _aliases(subject)
        season = _season(subject)
        others = []
        for row in similar:
            titles = [name for name in (row.get("name_cn"), row.get("name")) if name]
            others.append({"keys": sorted({canonical_title(split_season(name)[0]) for name in titles}), "season": _season(row),
                           "date": row.get("date") or None, "format": _subject_format(row)})
        return {"names": names, "season": season, "date": subject.get("date"),
                "format": _subject_format(subject), "others": others}

    @property
    def shared(self) -> bool:
        """Whether another show has the same name, season and kind, such as a remake."""
        extra = {"movie", "ova", "oad"}
        return any(other["season"] == self.season and self.keys & set(other["keys"])
                   and (other["format"] in extra) == (self.format in extra) for other in self.others)

    def _seasons_in(self, title: str) -> set:
        """Every season the title mentions; "White Album 2 S01" mentions two."""
        seasons = set(seasons_in(title))
        text = same_digits(title)
        # "3-gatsu no Lion 2", "Durarara!!x2" and "Name II" also say which season it is.
        for pattern in self.patterns:
            match = re.search(pattern.pattern + r"[\s!?]*[x×]?\s*(?:([2-9])|(ii|iii|iv))(?=\s*(?:$|[\W_]))(?!\s*[-~]\s*\d)", text)
            if match:
                seasons.add(int(match[1]) if match[1] else next(n for n, roman in ROMAN.items() if roman == match[2]))
        return seasons

    def season_doubt(self, title: str) -> str:
        """For a person choosing: "other" season, "unclear" which one, or nothing to remark."""
        seasons = self._seasons_in(title)
        if seasons - set(self.by_season) - {self.season}:
            return "other"
        return "unclear" if self.season > 1 and not seasons else ""

    def fits(self, title: str, published: Optional[datetime] = None) -> bool:
        text = unicodedata.normalize("NFKC", title).casefold()
        seasons = self._seasons_in(text) or {1}
        if len(seasons) > 1 or not seasons <= set(self.by_season) or _NOT_ANIME.search(text):
            return False
        season = next(iter(seasons))
        kind = _explicit_format(title)
        if kind in ("movie", "ova", "oad") and kind != self.format:
            return False
        key = canonical_title(text)
        if any(tail in key for tail in self.tails):
            return False
        if published:
            day = published.astimezone(CHINA).strftime("%Y-%m-%d")
            if self.date and day < self.date:
                return False
            for other in self.others:
                # While the next season airs, a title without a season may mean either.
                if (self.season == 1 and other["season"] > 1 and other["date"] and self.keys & set(other["keys"])
                        and split_season(text)[1] is None
                        and other["date"] <= day <= _days_after(other["date"], 200)):
                    return False
        return any(self._named_by(part, season) for part in _BRACKETS.split(same_digits(split_season(text)[0])))

    def _named_by(self, part: str, season: int) -> bool:
        marked = part
        for pattern in self.patterns:
            # A name that needs its season does not count without it.
            marked = pattern.sub(lambda match: "\0" if canonical_title(match[0]) in self.by_season[season]
                                 or canonical_title(match[0]) in self.keys else match[0], marked)
        if "\0" not in marked:
            return False
        for piece in re.split(r"[/|_]|\s-\s", marked):
            if "\0" in piece:
                rest = piece.replace("\0", " ")
                if season > 1:
                    rest = re.sub(rf"^\s*(?:{season}|{ROMAN.get(season, season)})\b", "", rest)
                rest = _FILLER.sub(" ", rest)
                if not canonical_title(rest):
                    return True
        return False


def _days_after(day: str, days: int) -> str:
    try:
        return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")
    except ValueError:
        return "9999"
