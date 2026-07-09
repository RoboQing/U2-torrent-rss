#!/usr/bin/env python3
"""U2 CatchMagic RSS service.

Adapted from zS1m/U2-CatchMagic-RSS so it can be configured by environment
variables in Docker Compose instead of editing constants in source code.
"""

from __future__ import annotations

import gc
import json
import os
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from time import sleep, time
from typing import Any
import xml.etree.ElementTree as ET
from xml.dom import minidom

import pytz
from bs4 import BeautifulSoup
from loguru import logger
from requests import ConnectTimeout, ReadTimeout, get


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return int(value)


def env_list(name: str) -> list[str]:
    value = os.environ.get(name, "")
    return [part.strip() for part in re.split(r"[\n|,]+", value) if part.strip()]


def env_size_filter() -> list[float]:
    values = env_list("U2_SIZE_FILTER")
    if not values:
        return [0.0, -1.0]
    if len(values) != 2:
        raise ValueError("U2_SIZE_FILTER must be two comma-separated GB values, for example 0,-1")
    return [float(values[0]), float(values[1])]


def parse_u2_size_bytes(size_text: str) -> int:
    normalized = size_text.strip().replace(",", ".").replace("Б", "B").replace("袘", "B")
    parts = normalized.split()
    if len(parts) < 2:
        raise ValueError(f"Invalid U2 size: {size_text!r}")
    num = float(parts[0])
    unit = parts[1]
    powers = {
        "B": 0,
        "KiB": 1,
        "MiB": 2,
        "GiB": 3,
        "TiB": 4,
        "PiB": 5,
        "KB": 1,
        "MB": 2,
        "GB": 3,
        "TB": 4,
        "PB": 5,
    }
    if unit not in powers:
        raise ValueError(f"Unsupported U2 size unit: {unit!r}")
    return int(num * 1024 ** powers[unit])


def cookie_config() -> dict[str, str]:
    cookie = os.environ.get("U2_COOKIE", "").strip()
    if not CATCH_MAGIC_ENABLED:
        return {}
    if not cookie:
        raise RuntimeError("U2_COOKIE is required.")
    return {"nexusphp_u2": cookie}


DATA_DIR = Path(os.environ.get("U2_DATA_DIR", "/data"))
LOG_PATH = DATA_DIR / "catch_magic.log"
DATA_PATH = DATA_DIR / "catch_magic.data.json"
RSS_PATH = DATA_DIR / "rss.xml"

CATCH_MAGIC_ENABLED = env_bool("CATCH_MAGIC", True)
COOKIES = cookie_config()
INTERVAL = env_int("U2_INTERVAL", 120)
API_TOKEN = os.environ.get("U2_API_TOKEN", "").strip()
UID = env_int("U2_UID", 0)
PROXIES = {
    "http": os.environ.get("U2_PROXY_HTTP", ""),
    "https": os.environ.get("U2_PROXY_HTTPS", ""),
}

MAX_SEEDER_NUM = env_int("U2_MAX_SEEDER_NUM", 5)
DOWNLOAD_NON_FREE = env_bool("U2_DOWNLOAD_NON_FREE", False)
MIN_DAY = env_int("U2_MIN_DAY", 7)
DOWNLOAD_OLD = env_bool("U2_DOWNLOAD_OLD", True)
DOWNLOAD_NEW = env_bool("U2_DOWNLOAD_NEW", False)
MAGIC_SELF = env_bool("U2_MAGIC_SELF", False)
EFFECTIVE_DELAY = env_int("U2_EFFECTIVE_DELAY", 60)
DOWNLOAD_DEAD_TO = env_bool("U2_DOWNLOAD_DEAD_TO", False)
CHECK_PEERLIST = env_bool("U2_CHECK_PEERLIST", False)
DA_QIAO = env_bool("U2_DA_QIAO", True)
MIN_RE_DL_DAYS = env_int("U2_MIN_RE_DL_DAYS", 0)
CAT_FILTER = env_list("U2_CAT_FILTER")
SIZE_FILTER = env_size_filter()
NAME_FILTER = env_list("U2_NAME_FILTER")

RSS_MAX_ITEMS = env_int("U2_RSS_MAX_ITEMS", 20)
RSS_TITLE = os.environ.get("U2_RSS_TITLE", "U2 CatchMagic")
RSS_LINK = os.environ.get("U2_RSS_LINK", "https://u2.dmhy.org/")
RSS_DESCRIPTION = os.environ.get("U2_RSS_DESCRIPTION", "Auto-generated RSS feed for qbit-rss-space-manager.")
RSS_HTTP_BIND = os.environ.get("U2_RSS_HTTP_BIND", "0.0.0.0")
RSS_HTTP_PORT = env_int("U2_RSS_HTTP_PORT", 8787)
TZ_NAME = os.environ.get("TZ", "Asia/Shanghai")

R_ARGS = {
    "cookies": COOKIES,
    "headers": {
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.5112.81 Safari/537.36"
        )
    },
    "timeout": env_int("U2_TIMEOUT", 20),
    "proxies": {key: value for key, value in PROXIES.items() if value},
}


class ApiFallbackError(RuntimeError):
    pass


def api_promotions_from_response(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ApiFallbackError(f"U2 API response is not an object: {type(payload).__name__}")
    data = payload.get("data")
    if not isinstance(data, dict):
        message = payload.get("message") or payload.get("msg") or payload.get("error") or "missing data"
        raise ApiFallbackError(f"U2 API response missing data: {message}")
    promotions = data.get("promotion")
    if not isinstance(promotions, list):
        raise ApiFallbackError("U2 API response missing data.promotion list")
    return promotions


class CatchMagic:
    pre_suf = [
        ["时区", "，点击修改。"],
        ["時區", "，點擊修改。"],
        ["Current timezone is ", ", click to change."],
    ]

    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.checked: deque[int] = deque([], maxlen=200)
        self.magic_id_0: int | None = None
        self.tid_add_time: dict[str, float] = {}
        self.rss_items: deque[dict[str, Any]] = deque([], maxlen=RSS_MAX_ITEMS)
        self.rss_guids: deque[str] = deque([], maxlen=RSS_MAX_ITEMS)

        try:
            with DATA_PATH.open("r", encoding="utf-8") as fp:
                data = json.load(fp)
                self.checked = deque(data.get("checked", []), maxlen=200)
                self.magic_id_0 = data.get("id_0")
                self.tid_add_time = data.get("add_time", {})
                self.rss_items = deque(data.get("rss_items", []), maxlen=RSS_MAX_ITEMS)
                self.rss_guids = deque(data.get("rss_guids", []), maxlen=RSS_MAX_ITEMS)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        self.first_time = True

    def info_from_u2(self):
        all_checked = True if self.first_time and not self.magic_id_0 else False
        index = 0
        id_0 = self.magic_id_0

        while True:
            soup = self.get_soup(f"https://u2.dmhy.org/promotion.php?action=list&page={index}")
            user_id = soup.find("table", {"id": "info_block"}).a["href"][19:]

            for i, tr in filter(lambda tup: tup[0] > 0, enumerate(soup.find("table", {"width": "99%"}))):
                magic_id = int(tr.contents[0].string)
                if index == 0 and i == 1:
                    self.magic_id_0 = magic_id
                    if self.first_time and id_0 and magic_id - id_0 > 10 * INTERVAL:
                        all_checked = True
                if tr.contents[5].string in ["Expired", "已失效"] or magic_id == id_0:
                    all_checked = True
                    break

                if tr.contents[1].string in ["魔法", "Magic", "БР"]:
                    is_public = not tr.contents[3].a and tr.contents[3].string in ["所有人", "Everyone", "Для всех"]
                    is_self = MAGIC_SELF and tr.contents[3].a and tr.contents[3].a["href"][19:] == user_id
                    if (is_public or is_self) and tr.contents[5].string not in ["Terminated", "终止", "終止", "Прекращён"]:
                        if tr.contents[2].a:
                            tid = int(tr.contents[2].a["href"][15:])
                            if magic_id not in self.checked:
                                if self.first_time and all_checked:
                                    self.checked.append(magic_id)
                                else:
                                    yield magic_id, tid
                                continue

                if magic_id not in self.checked:
                    self.checked.append(magic_id)

            if all_checked:
                break
            index += 1

    def info_from_api(self):
        if not UID:
            raise RuntimeError("U2_UID is required when U2_API_TOKEN is set.")
        r_args = {"timeout": R_ARGS.get("timeout"), "proxies": R_ARGS.get("proxies")}
        params = {"uid": UID, "token": API_TOKEN, "scope": "public", "maximum": 30}
        pro_list = api_promotions_from_response(get("https://u2.kysdm.com/api/v1/promotion", **r_args, params=params).json())
        if MAGIC_SELF:
            params["scope"] = "private"
            private = api_promotions_from_response(get("https://u2.kysdm.com/api/v1/promotion", **r_args, params=params).json())
            pro_list.extend([data for data in private if data["for_user_id"] == UID])

        for pro_data in pro_list:
            magic_id = pro_data["promotion_id"]
            tid = pro_data["torrent_id"]
            if magic_id == self.magic_id_0:
                break
            if magic_id not in self.checked:
                if self.first_time and not self.magic_id_0:
                    self.checked.append(magic_id)
                else:
                    yield magic_id, tid
        if pro_list:
            self.magic_id_0 = pro_list[0]["promotion_id"]

    def all_effective_magic(self):
        id_0 = self.magic_id_0

        if not API_TOKEN:
            yield from self.info_from_u2()
        else:
            try:
                yield from self.info_from_api()
            except Exception as exc:
                logger.warning(f"U2 API unavailable, falling back to page scraping: {exc}")
                yield from self.info_from_u2()

        if self.magic_id_0 != id_0:
            self.save_data()
        self.first_time = False

    def save_data(self) -> None:
        with DATA_PATH.open("w", encoding="utf-8") as fp:
            json.dump(
                {
                    "checked": list(self.checked),
                    "id_0": self.magic_id_0,
                    "add_time": self.tid_add_time,
                    "rss_items": list(self.rss_items),
                    "rss_guids": list(self.rss_guids),
                },
                fp,
                ensure_ascii=False,
                default=str,
            )

    def process_torrent(self, to_info: dict[str, Any]) -> None:
        tid = to_info["dl_link"].split("&passkey")[0].split("id=")[1]

        if tid in self.tid_add_time:
            logger.info(f"Torrent {tid} | Already processed recently.")
            return

        if CHECK_PEERLIST and to_info.get("last_dl_time"):
            peer_list = self.get_soup(f"https://u2.dmhy.org/viewpeerlist.php?id={tid}")
            for table in peer_list.find_all("table") or []:
                for tr in filter(lambda row: "nowrap" in str(row), table):
                    if tr.get("bgcolor"):
                        logger.info(f"Torrent {tid} | Already seeding/downloading.")
                        return

        self._append_rss_item(
            magic_id=to_info.get("magic_id", 0),
            tid=tid,
            to_name=to_info["to_name"],
            enclosure_url=to_info.get("dl_link"),
            length=to_info.get("length", 0),
        )
        self.write_rss()
        logger.info(f"Added to RSS: torrent {tid}, name {to_info['to_name']}")
        self.tid_add_time[tid] = time()

    def _append_rss_item(
        self,
        magic_id: int,
        tid: str,
        to_name: str,
        enclosure_url: str | None = None,
        length: int = 0,
    ) -> None:
        guid = f"u2:magic:{magic_id}:tid:{tid}"
        if guid in self.rss_guids:
            return

        self.rss_items.appendleft(
            {
                "title": f"[U2][Magic {magic_id}] {to_name} (tid={tid})",
                "link": f"https://u2.dmhy.org/details.php?id={tid}",
                "enclosure": enclosure_url or f"https://u2.dmhy.org/download.php?id={tid}&https=1",
                "length": int(length) if length else 0,
                "guid": guid,
                "pubDate": datetime.now(pytz.timezone(TZ_NAME)),
                "description": f"magic_id={magic_id} tid={tid}",
            }
        )
        self.rss_guids.appendleft(guid)

    def write_rss(self) -> None:
        rss = ET.Element("rss", {"version": "2.0"})
        channel = ET.SubElement(rss, "channel")

        ET.SubElement(channel, "title").text = RSS_TITLE
        ET.SubElement(channel, "link").text = RSS_LINK
        ET.SubElement(channel, "description").text = RSS_DESCRIPTION
        ET.SubElement(channel, "language").text = "zh-cn"
        ET.SubElement(channel, "ttl").text = "60"
        ET.SubElement(channel, "pubDate").text = format_datetime(datetime.now(pytz.timezone(TZ_NAME)))

        for item_data in list(self.rss_items):
            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = item_data["title"]
            ET.SubElement(item, "link").text = item_data["link"]
            ET.SubElement(item, "description").text = item_data.get("description", "")

            enclosure = ET.SubElement(item, "enclosure")
            enclosure.set("url", item_data["enclosure"])
            enclosure.set("length", str(item_data.get("length", 0)))
            enclosure.set("type", "application/x-bittorrent")

            guid = ET.SubElement(item, "guid")
            guid.set("isPermaLink", "false")
            guid.text = item_data["guid"]

            pub_dt = item_data.get("pubDate")
            if isinstance(pub_dt, datetime):
                ET.SubElement(item, "pubDate").text = format_datetime(pub_dt)
            else:
                ET.SubElement(item, "pubDate").text = str(pub_dt or "")

        xml_bytes = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
        pretty = minidom.parseString(xml_bytes).toprettyxml(indent="  ", encoding="utf-8")
        RSS_PATH.write_bytes(pretty)

    def start_rss_http(self) -> None:
        catch = self

        class Handler(BaseHTTPRequestHandler):
            def _send_rss_headers(self, content_length: int) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/xml; charset=utf-8")
                self.send_header("Content-Length", str(content_length))
                self.end_headers()

            def do_HEAD(self) -> None:
                self._serve(head_only=True)

            def do_GET(self) -> None:
                self._serve(head_only=False)

            def _serve(self, *, head_only: bool) -> None:
                if self.path.split("?", 1)[0] not in {"/", "/rss.xml"}:
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    catch.write_rss()
                    body = RSS_PATH.read_bytes()
                    self._send_rss_headers(len(body))
                    if not head_only:
                        self.wfile.write(body)
                except Exception:
                    self.send_response(500)
                    self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = HTTPServer((RSS_HTTP_BIND, RSS_HTTP_PORT), Handler)
        self.write_rss()
        t = Thread(target=server.serve_forever, daemon=True)
        t.start()
        logger.info(f"RSS HTTP server started on {RSS_HTTP_BIND}:{RSS_HTTP_PORT}")

    @classmethod
    def get_tz(cls, soup: BeautifulSoup):
        tz_info = soup.find("a", {"href": "usercp.php?action=tracker#timezone"})["title"]
        tz = [tz_info[len(pre) : -len(suf)].strip() for pre, suf in cls.pre_suf if tz_info.startswith(pre)][0]
        return pytz.timezone(tz)

    @staticmethod
    def timedelta(date: str, timezone) -> float:
        dt = datetime.strptime(date, "%Y-%m-%d %H:%M:%S")
        return time() - timezone.localize(dt).timestamp()

    @staticmethod
    def get_pro(td) -> list[float]:
        pro = {"ur": 1.0, "dr": 1.0}
        pro_dict = {"free": {"dr": 0.0}, "2up": {"ur": 2.0}, "50pct": {"dr": 0.5}, "30pct": {"dr": 0.3}, "custom": {}}
        for img in td.select("img") or []:
            if not [pro.update(data) for key, data in pro_dict.items() if key in img["class"][0]]:
                pro[{"arrowup": "ur", "arrowdown": "dr"}[img["class"][0]]] = float(img.next.text[:-1].replace(",", "."))
        return list(pro.values())

    @staticmethod
    def get_soup(url: str) -> BeautifulSoup:
        magic_page = get(url, **R_ARGS).text
        if url != "https://u2.dmhy.org/promotion.php?action=list&page=0":
            logger.debug(f"Checking page: {url}")
        return BeautifulSoup(magic_page.replace("\n", ""), "lxml")

    def analyze_magic(self, magic_id: int, tid: int) -> None:
        soup = self.get_soup(f"https://u2.dmhy.org/details.php?id={tid}")
        aa = soup.select("a.index")
        if len(aa) < 2:
            logger.info(f"Torrent {tid} | deleted, passed")
            return

        to_info = {
            "to_name": aa[0].text[5:-8],
            "dl_link": f"https://u2.dmhy.org/{aa[1]['href']}",
            "magic_id": magic_id,
        }

        title = soup.find("h1", {"align": "center", "id": "top"}).text
        if NAME_FILTER and any(value in title or value in to_info["to_name"] for value in NAME_FILTER):
            return

        if CAT_FILTER and soup.time.parent.contents[7].strip() not in CAT_FILTER:
            return

        try:
            to_info["length"] = parse_u2_size_bytes(soup.time.parent.contents[5].strip())
        except Exception as exc:
            logger.warning(f"Torrent {tid} | cannot parse size: {exc}")

        if SIZE_FILTER and not (SIZE_FILTER[0] <= 0 and SIZE_FILTER[1] == -1):
            size_str = soup.time.parent.contents[5].strip().replace(",", ".").replace("Б", "B")
            num, unit = size_str.split(" ")
            size_power = ["MiB", "GiB", "TiB", "喵", "寄", "烫", "egamay", "igagay", "eratay"].index(unit) % 3
            gb = float(num) * 1024 ** (size_power - 1)
            to_info["length"] = int(gb * 1024**3)
            if gb < SIZE_FILTER[0] or (SIZE_FILTER[1] != -1 and gb > SIZE_FILTER[1]):
                return

        if CHECK_PEERLIST or MIN_RE_DL_DAYS > 0:
            for tr in soup.find("table", {"width": "90%"}):
                if tr.td.text in ["My private torrent", "私人种子文件", "私人種子文件", "Ваш личный торрент"]:
                    time_str = tr.find_all("time")
                    to_info["last_dl_time"] = (
                        time() - self.timedelta(time_str[1].get("title") or time_str[1].text, self.get_tz(soup))
                        if time_str
                        else None
                    )
            if MIN_RE_DL_DAYS > 0 and to_info.get("last_dl_time") and time() - to_info["last_dl_time"] < 86400 * MIN_RE_DL_DAYS:
                return

        delta = self.timedelta(soup.time.get("title") or soup.time.text, self.get_tz(soup))
        seeder_count = int(re.search(r"(\d+)", soup.find("div", {"id": "peercount"}).b.text).group(1))
        magic_page_soup = None

        if delta < MIN_DAY * 86400:
            if DOWNLOAD_NEW and seeder_count <= MAX_SEEDER_NUM:
                promotion = [
                    self.get_pro(tr.contents[1])[1]
                    for tr in soup.find("table", {"width": "90%"})
                    if tr.td.text in ["流量优惠", "流量優惠", "Promotion", "Тип раздачи (Бонусы)"]
                ][0]
                if promotion <= 0:
                    self.process_torrent(to_info)
            return
        if not DOWNLOAD_OLD:
            return

        if not DOWNLOAD_NON_FREE:
            promotion = [
                self.get_pro(tr.contents[1])[1]
                for tr in soup.find("table", {"width": "90%"})
                if tr.td.text in ["流量优惠", "流量優惠", "Promotion", "Тип раздачи (Бонусы)"]
            ][0]
            if promotion > 0:
                magic_page_soup = self.get_soup(f"https://u2.dmhy.org/promotion.php?action=detail&id={magic_id}")
                tbody = magic_page_soup.find("table", {"width": "75%", "cellpadding": 4}).tbody
                if self.get_pro(tbody.contents[6].contents[1])[1] == 0:
                    time_tag = tbody.contents[4].contents[1].time
                    delay = -self.timedelta(time_tag.get("title") or time_tag.text, self.get_tz(magic_page_soup))
                    if not (-1 < delay < EFFECTIVE_DELAY):
                        return
                else:
                    return

        if seeder_count > 0 or DOWNLOAD_DEAD_TO:
            if seeder_count <= MAX_SEEDER_NUM:
                self.process_torrent(to_info)
            elif DA_QIAO:
                if not magic_page_soup:
                    magic_page_soup = self.get_soup(f"https://u2.dmhy.org/promotion.php?action=detail&id={magic_id}")
                comment = magic_page_soup.legend.parent.contents[1].text
                if ("搭" in comment and "桥" in comment) or ("加" in comment and "速" in comment):
                    self.process_torrent(to_info)

    def run(self) -> None:
        id_0 = self.magic_id_0
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {executor.submit(self.analyze_magic, magic_id, tid): magic_id for magic_id, tid in self.all_effective_magic()}
            if futures:
                error = False
                for future in as_completed(futures):
                    try:
                        future.result()
                        self.checked.append(futures[future])
                    except Exception as exc:
                        error = True
                        if isinstance(exc, (ReadTimeout, ConnectTimeout)):
                            logger.error(exc)
                        else:
                            logger.exception(exc)
                if error:
                    self.magic_id_0 = id_0
                self.save_data()


@logger.catch()
def main_loop() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logger.add(level="DEBUG", sink=str(LOG_PATH), rotation="2 MB")
    if not CATCH_MAGIC_ENABLED:
        logger.info("CATCH_MAGIC is false; U2 CatchMagic RSS service is idle.")
        while True:
            sleep(3600)

    catcher = CatchMagic()
    catcher.start_rss_http()

    while True:
        try:
            catcher.run()
        except Exception as exc:
            logger.error(f"Run Error: {exc}")
        finally:
            gc.collect()
            sleep(INTERVAL)


if __name__ == "__main__":
    main_loop()
