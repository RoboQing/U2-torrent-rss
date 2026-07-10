#!/usr/bin/env python3
"""
qBittorrent RSS space manager

Goal:
  - Read torrent entries from an RSS URL.
  - Before adding each new torrent, check local free space.
  - If space is insufficient, delete only old completed qBittorrent torrents + data.
  - Never delete unfinished/downloading torrents.

Tested against qBittorrent Web API v2 style endpoints.

Usage example:
  export QB_PASSWORD='your_webui_password'
  export QB_RSS_URL='https://u2.dmhy.org/torrentrss.php?...&passkey=SECRET&linktype=dl'

  python3 qbit_rss_space_manager.py \
    --qb-url http://127.0.0.1:8080 \
    --qb-user admin \
    --save-path /downloads \
    --dry-run

Run for real:
  python3 qbit_rss_space_manager.py --save-path /downloads --yes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
import xml.etree.ElementTree as ET

import requests


COMPLETE_STATES = {
    "uploading",   # seeding and uploading
    "stalledUP",   # seeding but no current connection
    "queuedUP",    # queued for upload/seeding
    "pausedUP",    # paused but completed
    "forcedUP",    # forced seeding/uploading
}


@dataclass
class RssItem:
    item_id: str
    title: str
    url: str
    page_url: str = ""
    published: str = ""
    size_hint: int | None = None


@dataclass
class PeerStats:
    seeders: int
    leechers: int | None = None


@dataclass
class AllocatedCapacityStatus:
    total_capacity: int
    allocated_bytes: int
    reserved_bytes: int
    new_torrent_size: int
    available_bytes: int
    fits: bool


@dataclass
class PreparedAdd:
    item: RssItem
    torrent_name: str
    torrent_size: int | None
    torrent_bytes: bytes | None
    filename: str
    info_hash: str | None = None
    duplicate: bool = False


class BencodeError(ValueError):
    pass


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def parse_size(value: str | int | None) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    s = str(value).strip().upper()
    if not s:
        return 0
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGTPE]?I?B?|B)?", s)
    if not m:
        raise argparse.ArgumentTypeError(f"Invalid size: {value!r}. Examples: 500M, 10G, 1.5T")
    num = float(m.group(1))
    unit = (m.group(2) or "B").upper()
    powers = {
        "B": 0, "": 0,
        "K": 1, "KB": 1, "KIB": 1,
        "M": 2, "MB": 2, "MIB": 2,
        "G": 3, "GB": 3, "GIB": 3,
        "T": 4, "TB": 4, "TIB": 4,
        "P": 5, "PB": 5, "PIB": 5,
        "E": 6, "EB": 6, "EIB": 6,
    }
    return int(num * (1024 ** powers[unit]))


def parse_allocation_limit(value: str | int | None) -> int:
    try:
        limit = parse_size(value)
    except Exception as exc:
        raise ValueError(str(exc)) from exc
    if limit <= 0:
        raise ValueError("BUFFER must be set to qBittorrent's maximum allocated capacity, for example 500G.")
    return limit


def human_size(n: int | float) -> str:
    n = float(n)
    for unit in ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]:
        if abs(n) < 1024 or unit == "PiB":
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} PiB"


def redact_url(url: str) -> str:
    parsed = urlparse(url)
    sensitive = {"passkey", "auth", "token", "key", "apikey"}
    pairs = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        pairs.append((k, "******" if k.lower() in sensitive else v))
    return urlunparse(parsed._replace(query=urlencode(pairs)))


def rss_urls_from_args(values: Iterable[str | None]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        url = value.strip()
        if not url or url in seen:
            continue
        out.append(url)
        seen.add(url)
    return out


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"seen": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Cannot read state file {path}: {exc}") from exc


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def stable_item_id(title: str, url: str, guid: str = "") -> str:
    raw = guid.strip() or f"{title}\n{url}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def text_of(parent: ET.Element, tag: str) -> str:
    child = parent.find(tag)
    return (child.text or "").strip() if child is not None else ""


def child_text_any(parent: ET.Element, local_name: str) -> str:
    for child in list(parent):
        if child.tag.split("}")[-1] == local_name:
            return (child.text or "").strip()
    return ""


def extract_item_url(item: ET.Element) -> str:
    # RSS enclosure is the most reliable for direct .torrent feeds.
    for child in list(item):
        local = child.tag.split("}")[-1]
        if local == "enclosure" and child.attrib.get("url"):
            return child.attrib["url"].strip()

    # Atom-style link elements may contain href.
    for child in list(item):
        local = child.tag.split("}")[-1]
        href = child.attrib.get("href")
        if local == "link" and href:
            rel = child.attrib.get("rel", "")
            typ = child.attrib.get("type", "")
            if rel in {"enclosure", "alternate", ""} or "torrent" in typ:
                return href.strip()

    # Normal RSS <link>.
    url = child_text_any(item, "link")
    if url:
        return url

    # Some feeds use namespaced magnetURI/infoHash fields; this keeps the script conservative.
    for possible in ["magnetURI", "magnet", "url"]:
        url = child_text_any(item, possible)
        if url:
            return url

    return ""


def extract_item_page_url(item: ET.Element) -> str:
    # Normal RSS <link> is usually the details page, while enclosure is the .torrent URL.
    url = child_text_any(item, "link")
    if url:
        return url

    for child in list(item):
        local = child.tag.split("}")[-1]
        href = child.attrib.get("href")
        if local == "link" and href and child.attrib.get("rel", "") in {"alternate", ""}:
            return href.strip()

    return ""


def extract_item_size_hint(item: ET.Element) -> int | None:
    for child in list(item):
        local = child.tag.split("}")[-1]
        if local != "enclosure":
            continue
        try:
            length = int(child.attrib.get("length") or 0)
        except ValueError:
            return None
        return length if length > 0 else None
    return None


def parse_rss(xml_bytes: bytes) -> list[RssItem]:
    root = ET.fromstring(xml_bytes)
    items: list[ET.Element] = []

    # RSS 2.0
    items.extend(root.findall(".//channel/item"))

    # Atom fallback
    atom_ns = {"atom": "http://www.w3.org/2005/Atom"}
    items.extend(root.findall(".//atom:entry", atom_ns))

    parsed: list[RssItem] = []
    for item in items:
        title = child_text_any(item, "title") or "Untitled torrent"
        guid = child_text_any(item, "guid") or child_text_any(item, "id")
        published = child_text_any(item, "pubDate") or child_text_any(item, "published") or child_text_any(item, "updated")
        url = extract_item_url(item)
        if not url:
            continue
        parsed.append(
            RssItem(
                item_id=stable_item_id(title, url, guid),
                title=title,
                url=url,
                page_url=extract_item_page_url(item),
                published=published,
                size_hint=extract_item_size_hint(item),
            )
        )
    return parsed


def u2_details_url_for_item(item: RssItem) -> str | None:
    for candidate in [item.page_url, item.url]:
        if not candidate:
            continue
        parsed = urlparse(candidate)
        if not parsed.netloc.endswith("u2.dmhy.org"):
            continue
        if parsed.path.endswith("/details.php"):
            return candidate
        if parsed.path.endswith("/download.php"):
            torrent_id = ""
            for key, value in parse_qsl(parsed.query, keep_blank_values=True):
                if key == "id":
                    torrent_id = value
                    break
            if torrent_id:
                return urlunparse(parsed._replace(path="/details.php", query=urlencode({"id": torrent_id})))
    return None


def parse_u2_peer_stats(html_bytes: bytes) -> PeerStats | None:
    text = html_bytes.decode("utf-8", errors="replace")
    match = re.search(r"<div\b[^>]*\bid=[\"']peercount[\"'][^>]*>(.*?)</div>", text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    numbers = [int(value) for value in re.findall(r"\d+", match.group(1))]
    if not numbers:
        return None
    leechers = numbers[1] if len(numbers) > 1 else None
    return PeerStats(seeders=numbers[0], leechers=leechers)


def peer_filter_skip_reason(stats: PeerStats | None, *, max_seeders: int, min_leech_seed_ratio: float) -> str | None:
    if stats is None:
        return None
    if max_seeders >= 0 and stats.seeders > max_seeders:
        return f"seeders {stats.seeders} > {max_seeders}"
    if stats.seeders > 0 and stats.leechers is not None and min_leech_seed_ratio > 0:
        ratio = stats.leechers / stats.seeders
        if ratio < min_leech_seed_ratio:
            return f"leecher/seeder ratio {ratio:.2f} < {min_leech_seed_ratio:.2f}"
    return None


def peer_filter_skip_reason_for_item(
    http: requests.Session,
    item: RssItem,
    *,
    timeout: int,
    max_seeders: int,
    min_leech_seed_ratio: float,
) -> str | None:
    details_url = u2_details_url_for_item(item)
    if not details_url:
        print("Peer filter: no supported details URL; continuing.")
        return None
    try:
        html = fetch_url(http, details_url, timeout)
        stats = parse_u2_peer_stats(html)
    except Exception as exc:
        print(f"Peer filter: cannot fetch peer stats ({exc}); continuing.")
        return None
    if stats is None:
        print("Peer filter: cannot parse peer stats; continuing.")
        return None
    print(f"Peer filter: seeders={stats.seeders}, leechers={stats.leechers if stats.leechers is not None else 'unknown'}")
    return peer_filter_skip_reason(stats, max_seeders=max_seeders, min_leech_seed_ratio=min_leech_seed_ratio)


def bdecode(data: bytes) -> Any:
    def parse_at(i: int) -> tuple[Any, int]:
        if i >= len(data):
            raise BencodeError("Unexpected end of bencode data")
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            i += 1
            out = []
            while data[i:i + 1] != b"e":
                val, i = parse_at(i)
                out.append(val)
            return out, i + 1
        if c == b"d":
            i += 1
            out: dict[bytes, Any] = {}
            while data[i:i + 1] != b"e":
                key, i = parse_at(i)
                if not isinstance(key, bytes):
                    raise BencodeError("Dictionary key is not bytes")
                val, i = parse_at(i)
                out[key] = val
            return out, i + 1
        if b"0" <= c <= b"9":
            j = data.index(b":", i)
            length = int(data[i:j])
            start = j + 1
            end = start + length
            return data[start:end], end
        raise BencodeError(f"Invalid bencode token at offset {i}")

    value, end = parse_at(0)
    if end != len(data):
        raise BencodeError("Trailing bytes after bencode payload")
    return value


def bencode(value: Any) -> bytes:
    if isinstance(value, int):
        return b"i" + str(value).encode("ascii") + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode("ascii") + b":" + value
    if isinstance(value, str):
        return bencode(value.encode("utf-8"))
    if isinstance(value, list):
        return b"l" + b"".join(bencode(v) for v in value) + b"e"
    if isinstance(value, dict):
        chunks = []
        for key in sorted(value.keys()):
            if not isinstance(key, bytes):
                raise BencodeError("Only bytes dictionary keys are supported")
            chunks.append(bencode(key))
            chunks.append(bencode(value[key]))
        return b"d" + b"".join(chunks) + b"e"
    raise BencodeError(f"Cannot bencode {type(value)!r}")


def torrent_info(torrent_bytes: bytes) -> tuple[int, str, str]:
    meta = bdecode(torrent_bytes)
    if not isinstance(meta, dict) or b"info" not in meta:
        raise BencodeError("Torrent file has no info dictionary")
    info = meta[b"info"]
    if not isinstance(info, dict):
        raise BencodeError("Torrent info field is invalid")

    name_bytes = info.get(b"name") or info.get(b"name.utf-8") or b"unnamed"
    if isinstance(name_bytes, bytes):
        name = name_bytes.decode("utf-8", errors="replace")
    else:
        name = "unnamed"

    if b"files" in info:
        files = info[b"files"]
        if not isinstance(files, list):
            raise BencodeError("Torrent files field is invalid")
        total = 0
        for f in files:
            if isinstance(f, dict):
                total += int(f.get(b"length", 0))
    else:
        total = int(info.get(b"length", 0))

    infohash_v1 = hashlib.sha1(bencode(info)).hexdigest()
    return total, name, infohash_v1


def existing_torrent_hashes(torrents: Iterable[dict[str, Any]]) -> set[str]:
    hashes: set[str] = set()
    for torrent in torrents:
        torrent_hash = str(torrent.get("hash") or "").strip().lower()
        if torrent_hash:
            hashes.add(torrent_hash)
    return hashes


def magnet_info_hash(url: str) -> str | None:
    if not url.lower().startswith("magnet:"):
        return None
    parsed = urlparse(url)
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower() != "xt":
            continue
        prefix = "urn:btih:"
        if value.lower().startswith(prefix):
            return value[len(prefix):].lower()
    return None


def prepare_rss_item_for_add(
    *,
    http: requests.Session | None,
    item: RssItem,
    timeout: int,
    fallback_size: int | None,
    existing_hashes: set[str],
) -> PreparedAdd | None:
    torrent_bytes: bytes | None = None
    torrent_size: int | None = None
    torrent_name = item.title
    filename = "rss-item.torrent"
    info_hash: str | None = None

    if item.url.startswith("magnet:"):
        info_hash = magnet_info_hash(item.url)
        if info_hash and info_hash in existing_hashes:
            print(f"Skip duplicate: {torrent_name} | infohash={info_hash[:12]}")
            return PreparedAdd(item, torrent_name, None, None, filename, info_hash=info_hash, duplicate=True)
        if fallback_size is None:
            print("Skip: magnet link size is unknown; set --fallback-size to allow conservative cleanup.")
            return None
        torrent_size = fallback_size
        print(f"Magnet item; using fallback size {human_size(torrent_size)}")
    else:
        try:
            if http is None:
                raise RuntimeError("HTTP session is required for torrent downloads")
            torrent_bytes = fetch_url(http, item.url, timeout)
            torrent_size, torrent_name, info_hash = torrent_info(torrent_bytes)
            if info_hash.lower() in existing_hashes:
                print(f"Skip duplicate: {torrent_name} | infohash={info_hash[:12]}")
                return PreparedAdd(item, torrent_name, torrent_size, torrent_bytes, filename, info_hash=info_hash, duplicate=True)
            filename = re.sub(r"[^A-Za-z0-9._-]+", "_", torrent_name).strip("_")[:180] or "rss-item"
            if not filename.endswith(".torrent"):
                filename += ".torrent"
            print(f"Torrent: {torrent_name} | size={human_size(torrent_size)} | infohash={info_hash[:12]}")
        except Exception as exc:
            if item.size_hint and item.size_hint > 0:
                torrent_size = item.size_hint
                torrent_bytes = None
                print(f"Could not parse .torrent size ({exc}); using RSS size hint {human_size(torrent_size)}")
            elif fallback_size is None:
                print(f"Skip: cannot determine torrent size safely ({exc}). Set --fallback-size to override.")
                return None
            else:
                torrent_size = fallback_size
                print(f"Could not parse .torrent size; using fallback size {human_size(torrent_size)}")

    return PreparedAdd(item, torrent_name, torrent_size, torrent_bytes, filename, info_hash=info_hash)


class QBittorrent:
    def __init__(self, base_url: str, username: str, password: str, timeout: int = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.s = requests.Session()

    def login(self) -> None:
        r = self.s.post(
            f"{self.base_url}/api/v2/auth/login",
            data={"username": self.username, "password": self.password},
            timeout=self.timeout,
        )

        # qBittorrent newer WebAPI may return 204 No Content on successful login.
        if r.status_code in (200, 204):
            return

        raise RuntimeError(f"qBittorrent login failed: HTTP {r.status_code}, {r.text[:120]!r}")

    def app_version(self) -> str:
        r = self.s.get(f"{self.base_url}/api/v2/app/version", timeout=self.timeout)
        r.raise_for_status()
        return r.text.strip()

    def torrents(self, category: str | None = None) -> list[dict[str, Any]]:
        params = {}
        if category:
            params["category"] = category
        r = self.s.get(f"{self.base_url}/api/v2/torrents/info", params=params, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def categories(self) -> dict[str, Any]:
        r = self.s.get(f"{self.base_url}/api/v2/torrents/categories", timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def create_category(self, category: str, save_path: str = "") -> None:
        category = category.strip()
        if not category:
            return
        data = {"category": category}
        if save_path:
            data["savePath"] = save_path
        r = self.s.post(f"{self.base_url}/api/v2/torrents/createCategory", data=data, timeout=self.timeout)
        if getattr(r, "status_code", None) == 409:
            return
        r.raise_for_status()

    def ensure_category(self, category: str, save_path: str = "") -> bool:
        category = category.strip()
        if not category:
            return False
        if category in self.categories():
            return False
        self.create_category(category, save_path=save_path)
        return True

    def delete_torrent(self, torrent_hash: str, delete_files: bool = True) -> None:
        r = self.s.post(
            f"{self.base_url}/api/v2/torrents/delete",
            data={"hashes": torrent_hash, "deleteFiles": "true" if delete_files else "false"},
            timeout=self.timeout,
        )
        r.raise_for_status()

    def add_torrent_bytes(
        self,
        torrent_bytes: bytes,
        filename: str,
        save_path: str,
        category: str = "",
        tags: str = "",
        paused: bool = False,
        auto_tmm: bool | None = None,
    ) -> None:
        data = {
            "savepath": save_path,
            "paused": "true" if paused else "false",
        }
        if category:
            data["category"] = category
        if tags:
            data["tags"] = tags
        if auto_tmm is not None:
            data["autoTMM"] = "true" if auto_tmm else "false"
        files = {"torrents": (filename, torrent_bytes, "application/x-bittorrent")}
        r = self.s.post(f"{self.base_url}/api/v2/torrents/add", data=data, files=files, timeout=self.timeout)
        r.raise_for_status()

    def add_torrent_url(
        self,
        url: str,
        save_path: str,
        category: str = "",
        tags: str = "",
        paused: bool = False,
        auto_tmm: bool | None = None,
    ) -> None:
        data = {
            "urls": url,
            "savepath": save_path,
            "paused": "true" if paused else "false",
        }
        if category:
            data["category"] = category
        if tags:
            data["tags"] = tags
        if auto_tmm is not None:
            data["autoTMM"] = "true" if auto_tmm else "false"
        r = self.s.post(f"{self.base_url}/api/v2/torrents/add", data=data, timeout=self.timeout)
        r.raise_for_status()


def norm_path(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def is_under(path: str, root: str) -> bool:
    try:
        p = norm_path(path)
        r = norm_path(root)
        return os.path.commonpath([p, r]) == r
    except Exception:
        return False


def torrent_size_bytes(t: dict[str, Any]) -> int:
    return int(t.get("size") or t.get("total_size") or 0)


def get_free_bytes(path: str) -> int:
    return shutil.disk_usage(path).free


def torrent_is_in_path(t: dict[str, Any], path: str) -> bool:
    save_path = str(t.get("save_path") or "")
    content_path = str(t.get("content_path") or "")
    return bool((save_path and is_under(save_path, path)) or (content_path and is_under(content_path, path)))


def allocated_torrent_bytes(
    torrents: Iterable[dict[str, Any]],
    path: str,
    *,
    include_all_savepaths: bool = False,
) -> int:
    total = 0
    for torrent in torrents:
        if include_all_savepaths or torrent_is_in_path(torrent, path):
            total += torrent_size_bytes(torrent)
    return total


def allocated_capacity_status(
    *,
    total_capacity: int,
    allocated_bytes: int,
    reserved_bytes: int,
    new_torrent_size: int,
) -> AllocatedCapacityStatus:
    available_bytes = total_capacity - allocated_bytes - reserved_bytes
    return AllocatedCapacityStatus(
        total_capacity=total_capacity,
        allocated_bytes=allocated_bytes,
        reserved_bytes=reserved_bytes,
        new_torrent_size=new_torrent_size,
        available_bytes=available_bytes,
        fits=new_torrent_size <= available_bytes,
    )


def torrent_finished(t: dict[str, Any]) -> bool:
    state = str(t.get("state", ""))
    progress = float(t.get("progress") or 0.0)
    amount_left = int(t.get("amount_left") or 0)
    size = int(t.get("size") or t.get("total_size") or 0)
    completed = int(t.get("completed") or 0)

    # Conservative: must have no remaining bytes, progress basically complete,
    # and be in an UP/seeding-style state. This intentionally excludes DL states.
    return (
        state in COMPLETE_STATES
        and amount_left == 0
        and progress >= 0.999
        and (size <= 0 or completed >= int(size * 0.999))
    )


def candidate_sort_key(t: dict[str, Any]) -> tuple[int, int]:
    completion_on = int(t.get("completion_on") or 0)
    added_on = int(t.get("added_on") or 0)
    last_activity = int(t.get("last_activity") or 0)
    primary = completion_on or added_on or last_activity or 0
    return (primary, added_on or 0)


def tags_set(tags: str) -> set[str]:
    return {x.strip() for x in tags.split(",") if x.strip()}


def clean_until_enough_space(
    qb: QBittorrent,
    path: str,
    new_torrent_size: int,
    *,
    total_capacity: int,
    allocated_bytes: int,
    reserved_bytes: int,
    dry_run: bool,
    clean_category: str | None,
    clean_all_savepaths: bool,
    min_ratio: float,
    keep_days: int,
    protect_tags: set[str],
    delete_wait: float,
) -> tuple[bool, list[dict[str, Any]], int]:
    deleted: list[dict[str, Any]] = []
    status = allocated_capacity_status(
        total_capacity=total_capacity,
        allocated_bytes=allocated_bytes,
        reserved_bytes=reserved_bytes,
        new_torrent_size=new_torrent_size,
    )
    free_now = get_free_bytes(path)
    free_available = free_now - reserved_bytes
    filesystem_fits = new_torrent_size <= free_available

    if status.fits and filesystem_fits:
        print(
            "Allocated capacity OK: "
            f"available={human_size(status.available_bytes)}, required={human_size(new_torrent_size)}, "
            f"allocated={human_size(allocated_bytes)}, reserved_this_run={human_size(reserved_bytes)}, "
            f"free_available={human_size(free_available)}"
        )
        return True, deleted, allocated_bytes

    print(
        "Need cleanup: "
        f"available={human_size(status.available_bytes)}, required={human_size(new_torrent_size)}, "
        f"allocation_deficit={human_size(max(0, new_torrent_size - status.available_bytes))}, "
        f"free_available={human_size(free_available)}, "
        f"free_deficit={human_size(max(0, new_torrent_size - free_available))}, "
        f"allocated={human_size(allocated_bytes)}, reserved_this_run={human_size(reserved_bytes)}"
    )
    torrents = qb.torrents(category=clean_category)
    now = int(time.time())
    simulated_free = free_now

    candidates: list[dict[str, Any]] = []
    for t in torrents:
        if not torrent_finished(t):
            continue
        if not clean_all_savepaths:
            save_path = str(t.get("save_path") or "")
            content_path = str(t.get("content_path") or "")
            if not (save_path and is_under(save_path, path)) and not (content_path and is_under(content_path, path)):
                continue
        if min_ratio > 0 and float(t.get("ratio") or 0.0) < min_ratio:
            continue
        if keep_days > 0:
            completed_at = int(t.get("completion_on") or t.get("added_on") or 0)
            if completed_at > 0 and now - completed_at < keep_days * 86400:
                continue
        if protect_tags and (tags_set(str(t.get("tags") or "")) & protect_tags):
            continue
        candidates.append(t)

    candidates.sort(key=candidate_sort_key)

    if not candidates:
        print("No eligible completed torrents found for deletion.")
        return False, deleted, allocated_bytes

    for t in candidates:
        name = str(t.get("name") or "<unnamed>")
        h = str(t.get("hash") or "")
        size = torrent_size_bytes(t)
        ratio = float(t.get("ratio") or 0.0)
        completed_on = int(t.get("completion_on") or 0)

        print(f"Delete candidate: {name} | size={human_size(size)} | ratio={ratio:.3f} | hash={h[:12]}")
        deleted.append({"name": name, "hash": h, "size": size, "ratio": ratio, "completion_on": completed_on})

        if not dry_run:
            qb.delete_torrent(h, delete_files=True)
            if delete_wait > 0:
                time.sleep(delete_wait)
            free_after = get_free_bytes(path)
        else:
            simulated_free += size
            free_after = simulated_free
        allocated_bytes = max(0, allocated_bytes - size)

        status = allocated_capacity_status(
            total_capacity=total_capacity,
            allocated_bytes=allocated_bytes,
            reserved_bytes=reserved_bytes,
            new_torrent_size=new_torrent_size,
        )
        free_available = free_after - reserved_bytes
        filesystem_fits = new_torrent_size <= free_available
        print(
            f"After delete {'simulation' if dry_run else 'actual'}: "
            f"available={human_size(status.available_bytes)}, allocated={human_size(allocated_bytes)}, "
            f"free_available={human_size(free_available)}"
        )
        if status.fits and filesystem_fits:
            return True, deleted, allocated_bytes

    return status.fits and filesystem_fits, deleted, allocated_bytes


def fetch_url(session: requests.Session, url: str, timeout: int) -> bytes:
    headers = {"User-Agent": "qbit-rss-space-manager/1.0"}
    r = session.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    return r.content


def compile_optional(pattern: str | None) -> re.Pattern[str] | None:
    if not pattern:
        return None
    return re.compile(pattern, flags=re.IGNORECASE)


def filter_items(items: Iterable[RssItem], include: re.Pattern[str] | None, exclude: re.Pattern[str] | None) -> list[RssItem]:
    out: list[RssItem] = []
    for item in items:
        haystack = f"{item.title}\n{item.url}"
        if include and not include.search(haystack):
            continue
        if exclude and exclude.search(haystack):
            continue
        out.append(item)
    return out


def main() -> int:
    default_state = Path.home() / ".cache" / "qbit_rss_space_manager" / "seen.json"

    p = argparse.ArgumentParser(description="qBittorrent RSS importer with safe free-space cleanup.")
    p.add_argument("--rss-url", action="append", default=[], help="RSS feed URL. Can be repeated; feeds are processed one per run in order.")
    p.add_argument("--qb-url", default=os.environ.get("QB_URL", "http://127.0.0.1:8080"), help="qBittorrent WebUI URL")
    p.add_argument("--qb-user", default=os.environ.get("QB_USER", "admin"), help="qBittorrent WebUI username")
    p.add_argument("--qb-pass", default=os.environ.get("QB_PASSWORD"), help="qBittorrent WebUI password. Prefer env QB_PASSWORD.")
    p.add_argument("--save-path", required=True, help="Download path as seen by qBittorrent and by this script for disk free checks")
    p.add_argument("--buffer", default=os.environ.get("BUFFER"), help="Maximum qBittorrent allocated capacity. Example: 500G")
    p.add_argument("--fallback-size", default=None, help="Fallback size for magnet/unknown-size items. Example: 20G. If omitted, unknown-size items are skipped.")
    p.add_argument("--state-file", default=str(default_state), help="JSON file storing already processed RSS entries")
    p.add_argument("--max-items", type=int, default=10, help="Max new RSS items to process per run")
    p.add_argument("--include-regex", help="Only add RSS items whose title/url matches this regex")
    p.add_argument("--exclude-regex", help="Skip RSS items whose title/url matches this regex")
    p.add_argument("--peer-filter-enabled", action="store_true", default=env_bool("PEER_FILTER_ENABLED", True), help="Skip U2 RSS items by seeder/leecher policy when peer stats can be parsed")
    p.add_argument("--max-seeders", type=int, default=int(os.environ.get("MAX_SEEDER_NUM", "4")), help="Skip items with more than this many seeders when peer filtering is enabled. Use -1 to disable this rule.")
    p.add_argument("--min-leech-seed-ratio", type=float, default=float(os.environ.get("MIN_LEECH_SEED_RATIO", "2.0")), help="Skip items whose leecher/seeder ratio is below this value when peer filtering is enabled. Use 0 to disable this rule.")
    p.add_argument("--u2-cookie", default=os.environ.get("U2_COOKIE", ""), help="Optional U2 nexusphp_u2 cookie used to fetch U2 details pages for peer filtering")
    p.add_argument("--category", default="", help="Category assigned to newly added torrents")
    p.add_argument("--tags", default="rss-auto", help="Comma-separated tags assigned to newly added torrents")
    p.add_argument("--paused", action="store_true", help="Add new torrents paused")
    p.add_argument("--auto-tmm", choices=["true", "false"], help="Set Automatic Torrent Management on added torrents")
    p.add_argument("--clean-category", default=None, help="Only delete completed torrents from this qBittorrent category")
    p.add_argument("--clean-all-savepaths", action="store_true", help="Allow deleting eligible completed torrents outside --save-path")
    p.add_argument("--min-ratio", type=float, default=0.0, help="Only delete completed torrents with ratio >= this value. Example: 1.0")
    p.add_argument("--keep-days", type=int, default=0, help="Do not delete completed torrents newer than N days")
    p.add_argument("--protect-tag", action="append", default=[], help="Never delete torrents with this tag. Can be repeated.")
    p.add_argument("--delete-wait", type=float, default=2.0, help="Seconds to wait after each deletion before rechecking free space")
    p.add_argument("--timeout", type=int, default=30, help="HTTP timeout seconds")
    p.add_argument("--first-run-skip-existing", action="store_true", help="If state file does not exist, mark current RSS rows as seen and exit")
    p.add_argument("--dry-run", action="store_true", help="Show what would happen without adding/deleting/writing state")
    p.add_argument("--yes", action="store_true", help="Required for real add/delete actions")

    args = p.parse_args()

    rss_urls = rss_urls_from_args(args.rss_url or [os.environ.get("QB_RSS_URL")])
    if not rss_urls:
        eprint("Missing --rss-url or env QB_RSS_URL")
        return 2
    if not args.qb_pass:
        eprint("Missing --qb-pass or env QB_PASSWORD")
        return 2
    if not args.dry_run and not args.yes:
        eprint("Refusing real changes without --yes. Use --dry-run first.")
        return 2

    save_path = norm_path(args.save_path)
    if not os.path.isdir(save_path):
        eprint(f"--save-path does not exist or is not a directory on this machine: {save_path}")
        return 2

    try:
        capacity_limit = parse_allocation_limit(args.buffer)
    except ValueError as exc:
        eprint(str(exc))
        return 2
    fallback_size = parse_size(args.fallback_size) if args.fallback_size else None
    state_path = Path(args.state_file).expanduser()
    state_existed = state_path.exists()
    state = load_state(state_path)
    seen = set(state.get("seen", []))
    seen_initialized = bool(state.get("seen_initialized") or (state_existed and state.get("seen")))

    rss_index = int(state.get("rss_index") or 0) % len(rss_urls)
    rss_url = rss_urls[rss_index]
    state["rss_index"] = (rss_index + 1) % len(rss_urls)
    if not args.dry_run:
        save_state(state_path, state)
    print(f"RSS source {rss_index + 1}/{len(rss_urls)}")

    http = requests.Session()
    if args.u2_cookie:
        http.cookies.set("nexusphp_u2", args.u2_cookie)
    print(f"Fetching RSS: {redact_url(rss_url)}")
    rss_xml = fetch_url(http, rss_url, args.timeout)
    items = parse_rss(rss_xml)
    if not items:
        print("No RSS items found.")
        return 0

    include = compile_optional(args.include_regex)
    exclude = compile_optional(args.exclude_regex)
    items = filter_items(items, include, exclude)
    if not items:
        print("RSS had items, but none matched filters.")
        return 0

    if args.first_run_skip_existing and not seen_initialized:
        state["seen"] = sorted(seen | {item.item_id for item in items})
        state["seen_initialized"] = True
        if not args.dry_run:
            save_state(state_path, state)
        print(f"First run: marked {len(items)} current RSS rows as seen; no torrents added.")
        return 0

    new_items = [item for item in items if item.item_id not in seen]
    new_items = new_items[: max(args.max_items, 0)]
    print(f"RSS items={len(items)}, new-to-process={len(new_items)}")
    if not new_items:
        return 0

    qb = QBittorrent(args.qb_url, args.qb_user, args.qb_pass, timeout=args.timeout)
    qb.login()
    try:
        print(f"Connected to qBittorrent {qb.app_version()}")
    except Exception:
        print("Connected to qBittorrent")

    if args.category and not args.dry_run:
        try:
            created_category = qb.ensure_category(args.category, save_path=args.save_path)
        except Exception as exc:
            raise RuntimeError(f"Cannot ensure qBittorrent category {args.category!r}: {exc}") from exc
        if created_category:
            print(f"Created qBittorrent category: {args.category}")
        else:
            print(f"qBittorrent category ready: {args.category}")

    current_torrents = qb.torrents()
    existing_hashes = existing_torrent_hashes(current_torrents)
    allocated_bytes = allocated_torrent_bytes(
        current_torrents,
        save_path,
        include_all_savepaths=args.clean_all_savepaths,
    )
    reserved_bytes = 0
    print(
        "Allocated capacity baseline: "
        f"limit={human_size(capacity_limit)}, allocated={human_size(allocated_bytes)}, "
        f"available={human_size(capacity_limit - allocated_bytes)}"
    )
    auto_tmm: bool | None
    if args.auto_tmm is None:
        auto_tmm = None
    else:
        auto_tmm = args.auto_tmm == "true"

    changed_state = False
    for item in new_items:
        print("-" * 78)
        print(f"Item: {item.title}")

        if args.peer_filter_enabled:
            skip_reason = peer_filter_skip_reason_for_item(
                http,
                item,
                timeout=args.timeout,
                max_seeders=args.max_seeders,
                min_leech_seed_ratio=args.min_leech_seed_ratio,
            )
            if skip_reason:
                print(f"Skip by peer filter: {skip_reason}")
                continue

        prepared = prepare_rss_item_for_add(
            http=http,
            item=item,
            timeout=args.timeout,
            fallback_size=fallback_size,
            existing_hashes=existing_hashes,
        )
        if prepared is None:
            continue
        if prepared.duplicate:
            seen.add(item.item_id)
            changed_state = True
            continue

        new_torrent_size = int(prepared.torrent_size or 0)
        if new_torrent_size > capacity_limit:
            print(
                f"Skip add: torrent size {human_size(new_torrent_size)} exceeds "
                f"qBittorrent allocation limit {human_size(capacity_limit)}; no cleanup attempted."
            )
            continue

        ok, deleted, allocated_bytes = clean_until_enough_space(
            qb,
            save_path,
            new_torrent_size,
            total_capacity=capacity_limit,
            allocated_bytes=allocated_bytes,
            reserved_bytes=reserved_bytes,
            dry_run=args.dry_run,
            clean_category=args.clean_category,
            clean_all_savepaths=args.clean_all_savepaths,
            min_ratio=args.min_ratio,
            keep_days=args.keep_days,
            protect_tags=set(args.protect_tag or []),
            delete_wait=args.delete_wait,
        )
        if not ok:
            print(f"Skip add: still not enough allocated capacity for {prepared.torrent_name}. Required={human_size(new_torrent_size)}")
            continue

        if args.dry_run:
            print(f"DRY RUN: would add torrent: {prepared.torrent_name}")
        else:
            if prepared.torrent_bytes is not None:
                qb.add_torrent_bytes(
                    prepared.torrent_bytes,
                    filename=prepared.filename,
                    save_path=args.save_path,
                    category=args.category,
                    tags=args.tags,
                    paused=args.paused,
                    auto_tmm=auto_tmm,
                )
            else:
                qb.add_torrent_url(
                    item.url,
                    save_path=args.save_path,
                    category=args.category,
                    tags=args.tags,
                    paused=args.paused,
                    auto_tmm=auto_tmm,
                )
            print(f"Added: {prepared.torrent_name}")
            seen.add(item.item_id)
            changed_state = True
            if prepared.info_hash:
                existing_hashes.add(prepared.info_hash.lower())
        reserved_bytes += new_torrent_size
        print(f"Reserved this run: {human_size(reserved_bytes)}")

    if changed_state and not args.dry_run:
        state["seen"] = sorted(seen)
        state["seen_initialized"] = True
        save_state(state_path, state)
        print(f"State saved: {state_path}")
    elif args.dry_run:
        print("DRY RUN: state file unchanged.")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        eprint("Interrupted.")
        raise SystemExit(130)
