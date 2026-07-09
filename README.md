# qbit-rss-space-manager Docker

This Compose project contains two separate services:

- `u2-catchmagic-rss`: watches U2 magic promotions and exposes an RSS feed.
- `qbit-rss-space-manager`: reads RSS feeds, checks disk space, safely deletes old completed qBittorrent torrents when needed, and adds new torrents.

The default flow is:

```text
U2 magic promotions -> u2-catchmagic-rss /rss.xml -> qbit-rss-space-manager -> qBittorrent
```

## Files

- `qbit/`: qBittorrent RSS consumer, cleanup logic, and qbit Docker image.
- `u2-catchmagic/`: U2 CatchMagic RSS producer and U2 Docker image.
- `docker-compose.yml`: starts both services and wires qbit to the U2 RSS feed when `CATCH_MAGIC=True`.
- `.env.example`: basic starter configuration template.
- `README.md`: configuration reference.

## Usage

```bash
cp .env.example .env
# edit .env and fill QB_PASSWORD, QB_RSS_URL if needed, and U2_COOKIE when CATCH_MAGIC=True
# set QBIT_DOWNLOAD_PATH to the same host download directory qBittorrent uses

docker compose up -d --build
```

The starter `.env` looks like this:

```env
RSS_INTERVAL_SECONDS=120
QB_URL=http://host.docker.internal:8080
QB_RSS_URL=
QB_USER=admin
QB_PASSWORD=
SAVE_PATH=/downloads
QBIT_DOWNLOAD_PATH=./downloads
BUFFER=
PEER_FILTER_ENABLED=true
MAX_SEEDER_NUM=4
MIN_LEECH_SEED_RATIO=2.0
STATE_FILE=/state/seen.json
U2_COOKIE=
CATCH_MAGIC=True
```

Add advanced optional variables to `.env` only when you want to override the defaults listed below.

## Important Path Rule

`QBIT_DOWNLOAD_PATH` is the host directory mounted into the qbit container, and `SAVE_PATH` is the path inside the container that qBittorrent also sees. By default, Compose mounts `./downloads` to `/downloads`, so `SAVE_PATH=/downloads` works without editing `docker-compose.yml`. If qBittorrent uses another host download directory, set `QBIT_DOWNLOAD_PATH` to that host path and keep `SAVE_PATH` aligned with the container path.

## RSS Sources

`QB_RSS_URL` is the user-provided RSS source. When `CATCH_MAGIC=True`, qbit also appends the fixed internal CatchMagic feed:

```text
http://u2-catchmagic-rss:8787/rss.xml
```

That means the complete source list is:

```text
QB_RSS_URL, then http://u2-catchmagic-rss:8787/rss.xml
```

If `QB_RSS_URL` is empty and `CATCH_MAGIC=True`, only the CatchMagic feed is processed. If `CATCH_MAGIC=False`, `QB_RSS_URL` is required.

The qbit service processes one RSS source per interval, saves the next index in `STATE_FILE`, then sleeps until the next loop. If one source fails during a real run, the index has already advanced, so the next interval tries the next source.

## Oversized Torrent Safety

Before adding anything, the qbit service counts the total size qBittorrent has already allocated under `SAVE_PATH`, including downloading, completed, seeding, and paused torrents. It also tracks torrents already accepted during the current RSS run. `BUFFER` is the maximum total capacity qBittorrent is allowed to allocate; it must be set explicitly:

```text
allocated_qbit_size + reserved_this_run + new_torrent_size <= BUFFER
```

If this does not fit, qbit may delete eligible completed torrents according to the cleanup rules, subtract their sizes from the allocated total, and check again. If a torrent is larger than `BUFFER`, it is skipped and no cleanup is attempted.

Before space checks and cleanup, qbit also compares the new torrent infohash with existing qBittorrent torrents. If the torrent already exists, the RSS item is marked as seen and skipped, so a duplicate large torrent will not trigger deletion.

## qbit Environment Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `QB_PASSWORD` | Required, no default | qBittorrent WebUI password. |
| `CATCH_MAGIC` | `True` | When true, append the fixed internal CatchMagic RSS feed to the qbit RSS source list. |
| `QB_RSS_URL` | Unset | Optional user RSS feed URL. Required only when `CATCH_MAGIC=False`. |
| `QB_URL` | `http://host.docker.internal:8080` | qBittorrent WebUI base URL reachable from the qbit container. |
| `QB_USER` | `admin` | qBittorrent WebUI username. |
| `SAVE_PATH` | `/downloads` | Download path used for free-space checks and passed to qBittorrent for new torrents. |
| `QBIT_DOWNLOAD_PATH` | `./downloads` | Host download directory mounted to `/downloads` by `docker-compose.yml`. Set this to the same host directory qBittorrent uses. |
| `BUFFER` | Required, no default | Maximum total capacity qBittorrent may allocate under `SAVE_PATH`, such as `500G` or `1.5T`. |
| `RSS_INTERVAL_SECONDS` | `600` | Seconds to wait between qbit RSS runs. Must be a positive integer. |
| `STATE_FILE` | `/state/seen.json` | JSON file storing processed RSS entries and the next RSS source index. |
| `MAX_ITEMS` | `10` | Maximum new RSS items to process per run. |
| `FIRST_RUN_SKIP_EXISTING` | `true` | On first run with no initialized state, mark current RSS rows as seen without adding them. |
| `INCLUDE_REGEX` | Unset | Only process RSS items whose title or URL matches this regex. |
| `EXCLUDE_REGEX` | Unset | Skip RSS items whose title or URL matches this regex. |
| `PEER_FILTER_ENABLED` | `true` | When true, qbit tries to fetch U2 details pages for every RSS item and skips items by seeder/leecher policy when stats are available. |
| `MAX_SEEDER_NUM` | `4` | Skip items with more than this many seeders when peer filtering is enabled. Use `-1` to disable this rule. |
| `MIN_LEECH_SEED_RATIO` | `2.0` | Skip items whose leecher/seeder ratio is below this value when peer filtering is enabled. Use `0` to disable this rule. |
| `FALLBACK_SIZE` | Unset | Conservative size to assume for magnet links or torrents whose size cannot be parsed. If unset, unknown-size items are skipped. |
| `TORRENT_CATEGORY` | `rss` | qBittorrent category assigned to newly added torrents. The qbit service creates it automatically if missing. |
| `CATEGORY` | Unset | Backward-compatible alias for `TORRENT_CATEGORY`; only used when `TORRENT_CATEGORY` is unset. Prefer `TORRENT_CATEGORY`. |
| `TORRENT_TAGS` | `rss-auto` | Comma-separated tags assigned to newly added torrents. |
| `PAUSED` | `false` | Add new torrents paused when true. |
| `AUTO_TMM` | Unset | Set qBittorrent Automatic Torrent Management for added torrents. Valid values: `true` or `false`. |
| `CLEAN_CATEGORY` | `rss` | Only delete completed torrents from this qBittorrent category. Keep this aligned with `TORRENT_CATEGORY` unless you intentionally want cleanup to target another category. |
| `CLEAN_ALL_SAVEPATHS` | `false` | When true, cleanup may delete eligible completed torrents outside `SAVE_PATH`. |
| `MIN_RATIO` | `0.0` | Only delete completed torrents with ratio greater than or equal to this value. |
| `KEEP_DAYS` | `0` | Do not delete completed torrents newer than this many days. `0` disables the age protection. |
| `PROTECT_TAGS` | Unset | Comma-separated tags that protect torrents from deletion. |
| `DELETE_WAIT` | `30` | Seconds to wait after each deletion before checking free space again. |
| `TIMEOUT` | `30` | HTTP timeout in seconds for RSS, torrent downloads, and qBittorrent API calls. |
| `DRY_RUN` | `false` | When true, show what would be added/deleted without changing qBittorrent or the qbit state file. |

## U2 CatchMagic Environment Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `U2_COOKIE` | Required when `CATCH_MAGIC=True` | Value of the `nexusphp_u2` cookie. |
| `U2_API_TOKEN` | Unset | Optional U2 API token for promotion data. Falls back to page scraping if unset or API fails. |
| `U2_UID` | `0` | U2 user ID. Required when `U2_API_TOKEN` is set. |
| `U2_INTERVAL` | `120` | Seconds between U2 magic checks. |
| `U2_TIMEOUT` | `20` | HTTP timeout in seconds for U2 requests. |
| `U2_PROXY_HTTP` | Unset | HTTP proxy for U2 requests. |
| `U2_PROXY_HTTPS` | Unset | HTTPS proxy for U2 requests. |
| `U2_DATA_DIR` | `/data` | Directory for U2 RSS, state, and logs. |
| `U2_RSS_HTTP_BIND` | `0.0.0.0` | Address the U2 RSS HTTP server binds to inside the container. |
| `U2_RSS_HTTP_PORT` | `8787` | Container RSS HTTP port. Compose publishes it to the same host port by default. |
| `U2_RSS_MAX_ITEMS` | `20` | Maximum RSS items retained in the generated feed. |
| `U2_RSS_TITLE` | `U2 CatchMagic` | RSS channel title. |
| `U2_RSS_LINK` | `https://u2.dmhy.org/` | RSS channel link. |
| `U2_RSS_DESCRIPTION` | `Auto-generated RSS feed for qbit-rss-space-manager.` | RSS channel description. |
| `U2_MAX_SEEDER_NUM` | `5` | Maximum seeder count for normal processing. |
| `U2_DOWNLOAD_NON_FREE` | `false` | When true, allow non-free torrents. |
| `U2_MIN_DAY` | `7` | Torrents older than this many days are treated as old. |
| `U2_DOWNLOAD_OLD` | `true` | Whether old torrents may be emitted into RSS. |
| `U2_DOWNLOAD_NEW` | `false` | Whether new torrents may be emitted into RSS. |
| `U2_MAGIC_SELF` | `false` | Whether private magic for your own account may be considered. |
| `U2_EFFECTIVE_DELAY` | `60` | Seconds before free magic becomes effective that still count as safe to process. |
| `U2_DOWNLOAD_DEAD_TO` | `false` | Whether dead torrents with zero seeders may be emitted. |
| `U2_CHECK_PEERLIST` | `false` | Check peer list and skip torrents you are already downloading or seeding. |
| `U2_DA_QIAO` | `true` | Allow bridge/acceleration magic to bypass the normal max-seeder limit. |
| `U2_MIN_RE_DL_DAYS` | `0` | Minimum days before re-emitting a torrent you recently downloaded. |
| `U2_CAT_FILTER` | Unset | Category allow-list, separated by `|`, comma, or newlines. Example: `BDMV,Lossless Music`. |
| `U2_SIZE_FILTER` | `0,-1` | Torrent size range in GiB as `min,max`; `-1` means no upper limit. |
| `U2_NAME_FILTER` | Unset | Title substrings to exclude, separated by `|`, comma, or newlines. |
| `TZ` | `Asia/Shanghai` | Timezone used for logs and RSS timestamps. |

Boolean variables accept `1`, `true`, `yes`, `y`, or `on` as true values. Any other value is treated as false.

## Test Mode

Set this in `.env` first if you want to inspect qbit behavior without adding or deleting torrents:

```env
DRY_RUN=true
```

For real operation, remove it or set:

```env
DRY_RUN=false
```
